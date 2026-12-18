#!/usr/bin/env python3
"""Long computations (counterexample searches, enumerations, Lean builds) without polling from a model.

  jobs.py submit NAME [--dir DIR] [--cpus 0-5] -- COMMAND...
  jobs.py wait NAME [--timeout 3600] [--every 60]   # ONE blocking call: prints the outcome and the log tail
  jobs.py status [NAME]
  jobs.py tail NAME [-n 40]
  jobs.py kill NAME
  jobs.py watch NAME --then 'COMMAND'               # detached; runs COMMAND when the job ends ($JOB_EXIT set)

Backends: local (default) or ssh to a compute host. Configure in swarm.json:
  "jobs": {"host": "", "root": ".jobs"}             # local, job folders under ./.jobs
  "jobs": {"host": "user@host", "root": "/abs/path"}  # remote over ssh; root must be absolute   sanitize: allow
or with $JOBS_HOST and $JOBS_ROOT. Each job folder holds cmd, pid, log, exit, started, ended, cpus.
--cpus pins with `taskset -c` (Linux only) and sets OMP/OPENBLAS/MKL threads to the CPU count.

Why: a model that polls a long computation ("is it done yet?") re-sends its whole conversation on every
check. A script that waits costs nothing. Exit codes of wait: 0 ok, 1 failed, 2 lost, 124 timeout.
"""
import argparse, json, os, shlex, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import swarmcfg  # noqa: E402

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", "-o", "ServerAliveInterval=30"]


class Backend:
    def __init__(self, host, root):
        self.host = host
        if host and not root.startswith("/"):
            raise SystemExit("jobs: a remote root must be an absolute path (got %r)" % root)
        self.root = root if host else os.path.abspath(swarmcfg.expand(root))

    def sh(self, script, timeout=120):
        cmd = (SSH + [self.host, "sh -s"]) if self.host else ["sh", "-s"]
        p = subprocess.run(cmd, input=script, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=timeout)
        if self.host and p.returncode == 255:
            raise SystemExit("ssh to %s failed: %s" % (self.host, p.stderr.strip()))
        return p.returncode, p.stdout, p.stderr

    def jobdir(self, name):
        if not name.replace("-", "").replace("_", "").replace(".", "").isalnum():
            raise SystemExit("job name may only use letters, digits, - _ .")
        return "%s/%s" % (self.root, name)


def ncpus(spec):
    n = 0
    for part in spec.split(","):
        if "-" in part:
            a, b = part.split("-"); n += int(b) - int(a) + 1
        elif part.strip():
            n += 1
    return max(n, 1)


def submit(be, a):
    d = be.jobdir(a.name)
    cmd = " ".join(shlex.quote(c) for c in a.command) if len(a.command) > 1 else a.command[0]
    threads = ncpus(a.cpus) if a.cpus else 1
    pin = "taskset -c %s " % a.cpus if a.cpus else ""
    workdir = a.dir or ("." if be.host else os.getcwd())
    inner = ("cd %s && export OMP_NUM_THREADS=%d OPENBLAS_NUM_THREADS=%d MKL_NUM_THREADS=%d && %ssh -c %s"
             % (shlex.quote(workdir), threads, threads, threads, pin, shlex.quote(cmd)))
    wrapped = "echo $$ > %s/pid; (%s); rc=$?; echo $rc > %s/exit; date -u +%%Y-%%m-%%dT%%H:%%M:%%SZ > %s/ended" % (
        shlex.quote(d), inner, shlex.quote(d), shlex.quote(d))
    prep = """set -e
d=%(d)s
if [ -f "$d/pid" ] && [ ! -f "$d/exit" ] && kill -0 "$(cat "$d/pid")" 2>/dev/null; then echo "job %(name)s already running" >&2; exit 3; fi
rm -rf "$d"; mkdir -p "$d"
printf '%%s\\n' %(cmd)s > "$d/cmd"; printf '%%s\\n' %(cpus)s > "$d/cpus"
date -u +%%Y-%%m-%%dT%%H:%%M:%%SZ > "$d/started"
""" % {"d": shlex.quote(d), "name": a.name, "cmd": shlex.quote(cmd), "cpus": shlex.quote(a.cpus or "any")}
    if be.host:  # remote: detach with setsid so the job survives the ssh session
        prep += 'nohup setsid sh -c %s > "$d/log" 2>&1 < /dev/null &\n' % shlex.quote(wrapped)
        prep += 'i=0; while [ ! -s "$d/pid" ] && [ $i -lt 50 ]; do sleep 0.1; i=$((i+1)); done; echo "started %s (session $(cat "$d/pid"))"\n' % a.name
        rc, out, err = be.sh(prep)
        sys.stdout.write(out); sys.stderr.write(err)
        return rc
    rc, out, err = be.sh(prep)
    if rc:
        sys.stderr.write(err); return rc
    with open(os.path.join(d, "log"), "w") as log:
        p = subprocess.Popen(["sh", "-c", wrapped], stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    for _ in range(50):
        if os.path.exists(os.path.join(d, "pid")) and open(os.path.join(d, "pid")).read().strip():
            break
        time.sleep(0.05)
    print("started %s (session %d)" % (a.name, p.pid))
    return 0


STATUS_SH = r"""
for d in %(dirs)s; do
  [ -d "$d" ] || { printf '{"name": "%%s", "state": "unknown"}\n' "$(basename "$d")"; continue; }
  n=$(basename "$d"); st=running; rc=null
  if [ -f "$d/exit" ]; then st=done; rc=$(cat "$d/exit"); elif ! kill -0 "$(cat "$d/pid" 2>/dev/null)" 2>/dev/null; then st=lost; fi
  printf '{"name": "%%s", "state": "%%s", "exit": %%s, "started": "%%s", "ended": "%%s", "cpus": "%%s", "log_bytes": %%s}\n' \
    "$n" "$st" "$rc" "$(cat "$d/started" 2>/dev/null)" "$(cat "$d/ended" 2>/dev/null)" "$(cat "$d/cpus" 2>/dev/null)" "$(wc -c < "$d/log" 2>/dev/null | tr -d ' ' || echo 0)"
done
"""


def statuses(be, names):
    dirs = " ".join(shlex.quote(be.jobdir(n)) for n in names) if names else "%s/*" % shlex.quote(be.root)
    _, out, _ = be.sh(STATUS_SH % {"dirs": dirs})
    return [json.loads(l) for l in out.splitlines() if l.startswith("{")]


def status(be, a):
    for r in statuses(be, [a.name] if a.name else []):
        if r["state"] == "unknown" and not a.name:
            continue
        print("%-28s %-8s exit=%-4s cpus=%-8s started=%s ended=%s log=%sB" % (
            r["name"], r["state"], r.get("exit") if r.get("exit") is not None else "-", r.get("cpus") or "-",
            r.get("started") or "-", r.get("ended") or "-", r.get("log_bytes", "-")))
    return 0


def tail(be, a):
    rc, out, err = be.sh("tail -n %d %s/log" % (a.n, shlex.quote(be.jobdir(a.name))))
    sys.stdout.write(out or err)
    return rc


def wait(be, a):
    end = time.time() + a.timeout
    while True:
        st = statuses(be, [a.name])
        r = st[0] if st else {"state": "unknown"}
        if r["state"] in ("done", "lost", "unknown") or time.time() >= end:
            break
        time.sleep(min(a.every, max(0.2, end - time.time())))
    _, out, _ = be.sh("tail -n %d %s/log 2>/dev/null" % (a.n, shlex.quote(be.jobdir(a.name))))
    if r["state"] == "running":
        print("%s: still running after %ds (started %s). Log tail:" % (a.name, a.timeout, r.get("started")))
        sys.stdout.write(out); return 124
    print("%s: %s exit=%s started=%s ended=%s. Log tail:" % (a.name, r["state"], r.get("exit"), r.get("started"), r.get("ended")))
    sys.stdout.write(out)
    return 0 if r["state"] == "done" and r.get("exit") == 0 else (2 if r["state"] in ("lost", "unknown") else 1)


def watch(be, a):
    log = os.path.join(os.path.abspath(swarmcfg.expand(".jobs")) if be.host else be.root, "watch-%s.log" % a.name)
    os.makedirs(os.path.dirname(log), exist_ok=True)
    env_host = ["--host", be.host] if be.host else []
    waiter = [sys.executable, os.path.abspath(__file__), "--root", be.root] + env_host + [
        "wait", a.name, "--timeout", str(a.timeout), "--every", str(a.every)]
    sh = ("%s > %s 2>&1; export JOB_EXIT=$?; "
          'if [ "$JOB_EXIT" = 124 ]; then echo "watch %s: timed out, job still running, --then not run" >> %s; '
          "else %s >> %s 2>&1; fi") % (" ".join(shlex.quote(x) for x in waiter), shlex.quote(log), a.name, shlex.quote(log), a.then, shlex.quote(log))
    subprocess.Popen(["sh", "-c", sh], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    print("watching %s; the --then command runs when it ends (checked every %ds); log %s" % (a.name, a.every, log))
    return 0


def kill(be, a):
    script = """d=%(d)s
[ -f "$d/pid" ] || { echo "job %(name)s: no such job" >&2; exit 3; }
p=$(cat "$d/pid")
if [ -f "$d/exit" ] || ! kill -0 "$p" 2>/dev/null; then echo "job %(name)s is not running (exit $(cat "$d/exit" 2>/dev/null)); nothing killed" >&2; exit 3; fi
kill -TERM -- -"$p" 2>/dev/null; sleep 1; kill -KILL -- -"$p" 2>/dev/null
echo 143 > "$d/exit"; date -u +%%Y-%%m-%%dT%%H:%%M:%%SZ > "$d/ended"; echo "killed %(name)s (process group $p)"
""" % {"d": shlex.quote(be.jobdir(a.name)), "name": a.name}
    rc, out, err = be.sh(script)
    sys.stdout.write(out or err)
    return rc


def main(argv=None):
    cfg = swarmcfg.load()["jobs"]
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default=os.environ.get("JOBS_HOST", cfg.get("host", "")))
    ap.add_argument("--root", default=os.environ.get("JOBS_ROOT", cfg.get("root", ".jobs")))
    sp = ap.add_subparsers(dest="cmd", required=True)
    s = sp.add_parser("submit"); s.add_argument("name"); s.add_argument("--dir"); s.add_argument("--cpus")
    w = sp.add_parser("wait"); w.add_argument("name"); w.add_argument("--timeout", type=int, default=3600)
    w.add_argument("--every", type=float, default=60); w.add_argument("-n", type=int, default=20)
    st = sp.add_parser("status"); st.add_argument("name", nargs="?")
    t = sp.add_parser("tail"); t.add_argument("name"); t.add_argument("-n", type=int, default=40)
    k = sp.add_parser("kill"); k.add_argument("name")
    wa = sp.add_parser("watch"); wa.add_argument("name"); wa.add_argument("--then", required=True)
    wa.add_argument("--timeout", type=int, default=86400); wa.add_argument("--every", type=float, default=120)
    argv = list(sys.argv[1:] if argv is None else argv)
    command = []
    if "--" in argv:
        i = argv.index("--"); argv, command = argv[:i], argv[i + 1:]
    a = ap.parse_args(argv)
    be = Backend(a.host, a.root)
    if not be.host:
        os.makedirs(be.root, exist_ok=True)
    if a.cmd == "submit":
        a.command = command
        if not command:
            ap.error("submit needs a command after --")
    return {"submit": submit, "wait": wait, "status": status, "tail": tail, "kill": kill, "watch": watch}[a.cmd](be, a)


if __name__ == "__main__":
    sys.exit(main())
