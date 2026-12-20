"""Internal bounded-job supervisor module (not a standalone CLI; invoked by tools/jobs.py).

Copied into each bounded job directory for local or SSH execution. Enforces cgroup v2 memory,
swap, CPU affinity, and wall-time limits under `systemd-run --user` on Linux, with portable
fallbacks elsewhere. Serializes locked jobs using nonblocking `flock` polling that honors the
monotonic wall-time deadline and user stop marker before spawning any child process.
"""
import argparse
import ctypes
import errno
import fcntl
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import uuid


def memory(value):
    match = re.fullmatch(r"([1-9][0-9]*)([KMGT]?)B?", value.upper())
    if not match:
        raise argparse.ArgumentTypeError("expected positive bytes or a size such as 128M or 8G")
    return int(match[1]) * 1024 ** ("", "K", "M", "G", "T").index(match[2])


def arguments(parser):
    parser.add_argument("--mem", type=memory, help="memory limit in bytes or K/M/G/T")
    parser.add_argument("--wall", type=int, help="wall time limit in seconds (covers lock wait plus run)")
    parser.add_argument("--allowed-cpus", help="narrow allowed CPU block (cannot widen configured jobs.allowed_cpus)")
    parser.add_argument("--lock", help="serialize execution with an exclusive flock on this file (absolute for SSH)")


def cpu_set(spec):
    result = set()
    for part in spec.split(","):
        if not re.fullmatch(r"[0-9]+(-[0-9]+)?", part):
            raise ValueError("invalid CPU list")
        lo, hi = int(part.split("-")[0]), int(part.split("-")[-1])
        if lo > hi or hi > 65535:
            raise ValueError("invalid CPU range")
        result.update(range(lo, hi + 1))
    return result


def validate(args, allowed_cpus=None):
    cli_allowed = getattr(args, "allowed_cpus", None)
    configured_set = None
    effective_allowed = None
    if allowed_cpus is not None:
        try:
            configured_set = cpu_set(allowed_cpus)
        except ValueError as exc:
            raise SystemExit("invalid configured allowed_cpus: %s" % exc)
        effective_allowed = allowed_cpus
    if cli_allowed is not None:
        try:
            cli_set = cpu_set(cli_allowed)
        except ValueError as exc:
            raise SystemExit("invalid --allowed-cpus: %s" % exc)
        if configured_set is not None and not cli_set <= configured_set:
            raise SystemExit("CLI --allowed-cpus %s exceeds configured CPU block %s" % (cli_allowed, allowed_cpus))
        effective_allowed = cli_allowed
        configured_set = cli_set

    if configured_set is not None:
        if args.cpus is None:
            args.cpus = effective_allowed
        else:
            try:
                requested = cpu_set(args.cpus)
            except ValueError as exc:
                raise SystemExit(str(exc))
            if not requested <= configured_set:
                raise SystemExit("requested CPUs %s exceed allowed block %s" % (args.cpus, effective_allowed))
    elif args.cpus is not None:
        try:
            cpu_set(args.cpus)
        except ValueError as exc:
            raise SystemExit(str(exc))
    if args.wall is None and args.mem is None:
        return False
    if args.wall is not None and args.wall < 1:
        raise SystemExit("--wall must be positive")
    return True


def launch(prep, args, workdir):
    config = json.dumps(dict(
        mem=args.mem,
        wall=args.wall,
        cpus=args.cpus,
        cwd=workdir,
        lock=getattr(args, "lock", None),
    ))
    return prep + """
printf '%%s\\n' %s > "$d/limits.json"
printf '%%s\\n' %s > "$d/limits.py"
python3 "$d/limits.py" start
""" % (shlex.quote(config), shlex.quote(Path(__file__).read_text()))


STOP = """
if [ -f "$d/limits.json" ]; then
  touch "$d/stop"
  i=0
  while [ ! -s "$d/exit" ] && [ $i -lt 100 ]; do sleep 0.1; i=$((i+1)); done
  [ -s "$d/exit" ] || { echo "stop not confirmed" >&2; exit 1; }
  echo "reason=$(cat "$d/reason")"
  exit 0
fi
"""


def details(row):
    return "".join(" %s=%s" % (key, row[key]) for key in ("reason", "limits") if row.get(key))


def systemd_available():
    if not (sys.platform == "linux" and shutil.which("systemd-run") and shutil.which("systemctl")):
        return False
    result = subprocess.run(["systemctl", "--user", "show", "-p", "ControlGroup", "--value"],
                            capture_output=True, text=True)
    group = Path("/sys/fs/cgroup" + result.stdout.strip())
    controllers = group / "cgroup.controllers"
    return (result.returncode == 0 and controllers.exists()
            and "memory" in controllers.read_text().split() and (group / "memory.swap.max").exists())


def _acquire_lock_polling(d, lock_path, deadline):
    """Acquire an exclusive flock without blocking past `deadline` or a user stop marker.

    Returns `(fd, None)` on acquisition, or `(None, reason)` if stopped/expired while queued.
    """
    if not lock_path:
        return None, None
    p = Path(lock_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(p), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        while True:
            if (d / "stop").exists():
                os.close(fd)
                return None, "killed:user"
            if deadline is not None and time.monotonic() >= deadline:
                os.close(fd)
                return None, "killed:wall"
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                    time.sleep(0.05)
                    continue
                raise
            # Recheck cancellation and deadline after acquiring, before spawning any payload.
            if (d / "stop").exists():
                os.close(fd)
                return None, "killed:user"
            if deadline is not None and time.monotonic() >= deadline:
                os.close(fd)
                return None, "killed:wall"
            return fd, None
    except BaseException:
        try:
            os.close(fd)
        except OSError:
            pass
        raise


def execute(d, cfg):
    # Check actual kernel settings before exec. A user manager can silently ignore properties.
    if cfg["mem"]:
        group = Path("/sys/fs/cgroup" + Path("/proc/self/cgroup").read_text().strip().split("::")[1])
        if (int((group / "memory.max").read_text()) > cfg["mem"]
                or int((group / "memory.swap.max").read_text()) != 0
                or int((group / "memory.oom.group").read_text()) != 1):
            raise RuntimeError("memory controls missing")
    if cfg["cpus"]:
        mask = os.sched_getaffinity(0)
        if not mask <= cpu_set(cfg["cpus"]):
            raise RuntimeError("CPU affinity missing")
        try:
            os.sched_setaffinity(0, mask)
        except PermissionError:
            pass
        else:
            raise RuntimeError("CPU affinity lock missing")
    os.dup2(1, 2)
    os.execv("/bin/sh", ["sh", "-c", (d / "cmd").read_text().rstrip("\n")])


def service(d, cfg):
    start = time.monotonic()
    deadline = (start + cfg["wall"]) if cfg["wall"] else None
    lock_fd, wait_reason = _acquire_lock_polling(d, cfg.get("lock"), deadline)
    if wait_reason:
        return {"killed:user": 143, "killed:wall": 124}[wait_reason], wait_reason
    try:
        remaining_wall = None
        if deadline is not None:
            if time.monotonic() >= deadline:
                return 124, "killed:wall"
            remaining_wall = max(1, math.ceil(deadline - time.monotonic()))
        unit = "job-" + uuid.uuid4().hex + ".service"
        props = ["KillMode=control-group", "TimeoutStopSec=1s", "NoNewPrivileges=yes"]
        if cfg["mem"]:
            props += ["MemoryMax=%d" % cfg["mem"], "MemorySwapMax=0", "OOMPolicy=kill"]
        if remaining_wall is not None:
            props.append("RuntimeMaxSec=%ds" % remaining_wall)
        if cfg["cpus"]:
            props += ["CPUAffinity=" + cfg["cpus"].replace(",", " "),
                      "SystemCallFilter=~sched_setaffinity", "SystemCallErrorNumber=EPERM"]
        cmd = ["systemd-run", "--user", "--wait", "--collect", "--pipe", "--unit=" + unit,
               "--working-directory=" + os.getcwd()]
        cmd += ["--property=" + p for p in props]
        cmd += ["--setenv=" + k for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "LEAN_NUM_THREADS", "PATH")]
        cmd += [sys.executable, str(d / "limits.py"), "exec"]
        stopped = False
        with (d / "service").open("w") as report:
            # Keep systemd diagnostics separate from arbitrary command output.
            proc = subprocess.Popen(cmd, stderr=report, env=dict(os.environ, LC_ALL="C"))
            while proc.poll() is None:
                if (d / "stop").exists() and not stopped:
                    stopped = subprocess.call(["systemctl", "--user", "stop", unit], stderr=report) == 0
                time.sleep(.1)
        report = (d / "service").read_text()
        print(report, end="")
        if "Finished with result: oom-kill" in report:
            return 137, "killed:memory"
        # TimeoutStopSec also yields "timeout" if a user stop required SIGKILL.
        if stopped:
            return 143, "killed:user"
        if "Finished with result: timeout" in report:
            return 124, "killed:wall"
        return proc.returncode, None
    finally:
        if lock_fd is not None:
            os.close(lock_fd)


def descendants(marker):
    # Include adopted children (Linux subreaper) and reparented macOS processes
    # that still carry the random environment token.
    options = ["-e"] if sys.platform == "linux" else ["eww", "-ax"]
    ps = subprocess.Popen(["ps", *options, "-o", "pid=,ppid=,rss=,command="],
                          stdout=subprocess.PIPE, text=True, errors="replace")
    rows, _ = ps.communicate()
    tree = {}
    found = {os.getpid()}
    for line in rows.splitlines():
        fields = line.split(None, 3)
        if len(fields) == 4 and all(field.isdecimal() for field in fields[:3]):
            pid, parent, rss = map(int, fields[:3])
            if pid == ps.pid:
                continue
            tree[pid] = parent, rss
            if marker in fields[3].split():
                found.add(pid)
    while True:
        children = {pid for pid, (parent, _) in tree.items() if parent in found}
        if children <= found:
            break
        found.update(children)
    found.remove(os.getpid())
    return {pid: tree[pid][1] * 1024 for pid in found}


def fallback(d, cfg):
    linux = sys.platform == "linux"
    start = time.monotonic()
    deadline = (start + cfg["wall"]) if cfg["wall"] else None
    lock_fd, wait_reason = _acquire_lock_polling(d, cfg.get("lock"), deadline)
    if wait_reason:
        return {"killed:user": 143, "killed:wall": 124}[wait_reason], wait_reason
    try:
        if (d / "stop").exists():
            return 143, "killed:user"
        if deadline is not None and time.monotonic() >= deadline:
            return 124, "killed:wall"
        cmd = ["sh", "-c", (d / "cmd").read_text().rstrip("\n")]
        if linux:
            ctypes.CDLL(None).prctl(36, 1, 0, 0, 0)  # PR_SET_CHILD_SUBREAPER
            if cfg["cpus"]:
                cmd = ["taskset", "-c", cfg["cpus"]] + cmd
            if cfg["mem"]:
                cmd = ["prlimit", "--as=%d" % cfg["mem"], "--"] + cmd
            if deadline is not None:
                rem = max(1, math.ceil(deadline - time.monotonic()))
                cmd = ["timeout", "--kill-after=1", str(rem)] + cmd
        token = uuid.uuid4().hex
        proc = subprocess.Popen(cmd, start_new_session=True, env=dict(os.environ, JOB_TOKEN=token))
        reason = None
        while proc.poll() is None:
            if (d / "stop").exists():
                reason = "killed:user"
            elif deadline is not None and time.monotonic() >= deadline:
                reason = "killed:wall"
            elif cfg["mem"] and sum(descendants("JOB_TOKEN=" + token).values()) > cfg["mem"]:
                reason = "killed:memory"
            if reason:
                break
            time.sleep(.1)
        if linux and reason is None and deadline is not None and proc.returncode in (124, 137) and time.monotonic() >= deadline - 0.25:
            reason = "killed:wall"
        for sig in (signal.SIGTERM, signal.SIGKILL):
            members = descendants("JOB_TOKEN=" + token)
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, sig)
                except ProcessLookupError:
                    pass
            for pid in members:
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    pass
            if sig == signal.SIGTERM and members:
                time.sleep(1)
        rc = proc.wait()
        if linux:
            while True:
                try:
                    os.wait()
                except ChildProcessError:
                    break
        return {"killed:user": 143, "killed:wall": 124, "killed:memory": 137}.get(reason, rc), reason
    finally:
        if lock_fd is not None:
            os.close(lock_fd)


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    if sys.argv[1] not in ("start", "run", "exec"):
        sys.stderr.write("job_limits.py is an internal supervisor invoked by tools/jobs.py\n")
        return 2
    d = Path(__file__).resolve().parent
    cfg = json.loads((d / "limits.json").read_text())
    if sys.argv[1] == "exec":
        execute(d, cfg)
        return 0
    if sys.argv[1] == "start":
        if cfg["cpus"]:
            (d / "cpus").write_text(cfg["cpus"] + "\n")
        if sys.platform == "linux" and cfg["cpus"]:
            os.sched_setaffinity(0, cpu_set(cfg["cpus"]))
        if systemd_available():
            mode = "systemd cgroup v2" + (" + locked affinity" if cfg["cpus"] else "")
        elif sys.platform == "linux":
            mode = "best effort Linux prlimit/timeout/taskset, per-process AS, swap and affinity changes possible, tree cleanup best effort"
        else:
            mode = "best effort macOS sampled RSS, no swap or CPU protection, tree cleanup best effort"
        if cfg.get("lock"):
            mode += " + flock"
        (d / "limits").write_text(mode + "\n")
        with (d / "log").open("w") as log:
            proc = subprocess.Popen([sys.executable, str(d / "limits.py"), "run"],
                                    start_new_session=True, stdin=subprocess.DEVNULL,
                                    stdout=log, stderr=subprocess.STDOUT)
        (d / "pid").write_text(str(proc.pid) + "\n")
        print("started %s (session %d) limits=%s" % (d.name, proc.pid, mode))
        return 0
    rc, reason = 125, None
    try:
        os.chdir(cfg["cwd"])
        for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
            os.environ[key] = str(len(cpu_set(cfg["cpus"])) if cfg["cpus"] else 1)
        runner = service if (d / "limits").read_text().startswith("systemd") else fallback
        rc, reason = runner(d, cfg)
    finally:
        if rc < 0:
            rc = 128 - rc
        (d / "reason").write_text((reason or ("exit:%d" % rc if rc else "ok")) + "\n")
        (d / "ended").write_text(time.strftime("%Y-%m-%dT%H:%M:%SZ\n", time.gmtime()))
        (d / "exit.tmp").write_text("%d\n" % rc)
        (d / "exit.tmp").replace(d / "exit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
