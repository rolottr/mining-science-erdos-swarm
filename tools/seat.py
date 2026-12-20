#!/usr/bin/env python3
"""Seat runner: run one agent CLI headless on one brief, inside a run folder, within concurrency limits.

  seat.py run (--role ROLE | --provider NAME) --brief FILE [--workdir DIR] [--name RUN] [--model M] [--effort E]
              [--review-of RUN] [--timeout S] [--detach] [--queue]
  seat.py wait RUN [--timeout S]        # one blocking call; never poll a run from the model
  seat.py status [RUN]
  seat.py providers                     # what swarm.json defines
  seat.py roles                         # named roles: tier, provider, effort, model

The runner knows no vendor. Each provider in swarm.json gives a command template:

  "claude": {"family": "anthropic", "max_concurrent": 2, "model": "...",
             "cmd": ["claude", "-p", "--model", "{model}"], "stdin": "brief", "result": "stdout"}

Placeholders: {brief_file} {result_file} {workdir} {model} {effort} {role} {run_dir} {name} {repo} (this
toolkit's folder).

Roles (swarm.json "roles") name a job at a tier: {"prover": {"provider": "codex", "model": "...", "effort": "high",
"tier": 3}}. `--role prover` resolves provider, model and effort from it; --model and --effort override. A model
left as a placeholder (<...>) is refused. The usage guard caps seat-hours per tier (usage.max_seat_hours_per_day_by_tier)
and refuses a seat whose tier is past its cap. `--review-of RUN` enforces the cross-family rule: a review of a run
must come from another model family. A seat's family is the role's "family" if set, else the family its model
name shows (claude-*, anthropic/* -> anthropic; gpt-*, o3, openai/* -> openai; gemini-*, google/* -> google; glm,
deepseek, qwen, llama, mistral, grok, kimi), else the provider's "family"; compared without case. So an
antigravity seat running a Claude model is the anthropic family. "stdin": "brief" pipes the
brief to the process; "result": "file" means the agent writes {result_file}, "stdout" means its standard
output is the result. Flags change between CLI versions: check them with `<cli> --help`.

Before anything runs (and before --detach returns), the runner checks that --brief and --workdir exist and
asks the usage guard; a refusal is reported at once with exit 2. A detached run writes meta.json immediately,
so `seat.py wait` always has something to wait for, and a refused or crashed child is reported, not waited on.

What the runner owns: the run folder (brief.md, cmd.json, meta.json, stdout.log, result.md), one slot per
concurrent run per provider (lock files; a dead process frees its slot), a timeout, and the usage guard
(tools/usage_guard.py) before start. meta.json records wall-clock seat time and the size of brief and
output, which the usage guard reads. Exit codes: the agent's own, 2 refused by the usage guard,
3 no free slot (without --queue), 124 timeout.
"""
import argparse, datetime as dt, fcntl, json, os, shutil, signal, subprocess, sys, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import swarmcfg  # noqa: E402

UTC = dt.timezone.utc


def now():
    return dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def runs_dir(cfg, override=None):
    d = os.path.abspath(swarmcfg.expand(override or cfg["runs_dir"]))  # agents run in --workdir, so paths must be absolute
    os.makedirs(d, exist_ok=True)
    return d


def alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def acquire(slot_dir, n):
    os.makedirs(slot_dir, exist_ok=True)
    for i in range(n):
        p = os.path.join(slot_dir, "slot-%d" % i)
        for _ in range(2):
            try:
                fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode()); os.close(fd)
                return p
            except FileExistsError:
                try:
                    pid = int(open(p).read().strip() or "0")
                except (OSError, ValueError):
                    pid = 0
                if pid and alive(pid):
                    break
                try:
                    os.unlink(p)  # stale slot of a dead run
                except OSError:
                    break
    return None


def fill(x, ctx):
    return x.format(**ctx) if isinstance(x, str) else x


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1)
    os.replace(tmp, path)


def cmd_run(a, cfg):
    caller_model = a.model
    caller_effort = a.effort
    seat, err = swarmcfg.resolve(cfg, a.role, a.provider, caller_model, caller_effort)
    if err:
        print(err); return 2
    if not seat.get("family") or seat["family"] in ("unknown",):
        print("cannot resolve model family for seat (set role/provider family in swarm.json)"); return 2
    a.provider, a.model, a.effort = seat["provider"], seat["model"], seat["effort"]
    prov = cfg["providers"][a.provider]
    rd = runs_dir(cfg, a.runs_dir)
    name = a.name or "%s-%s" % (a.provider, dt.datetime.now(UTC).strftime("%Y%m%d-%H%M%S"))
    run_dir = os.path.join(rd, name)
    if os.path.exists(os.path.join(run_dir, "meta.json")) and not a.child:
        print("run %s exists; pick another --name" % name); return 2

    # Checks that must fail loudly, before anything is detached (a detached child that dies early would leave
    # `seat.py wait` with nothing to wait for).
    if not os.path.isfile(a.brief):
        print("brief not found: %s" % a.brief); return 2
    if not os.path.isdir(a.workdir):
        print("workdir not found: %s (create it, e.g. mkdir -p %s, or git worktree add %s)" % (a.workdir, a.workdir, a.workdir))
        return 2
    if a.review_of:
        other = read_meta(os.path.join(rd, a.review_of))
        if not other or not other.get("family"):
            print("--review-of %s: no run with a recorded family" % a.review_of); return 2
        if str(other["family"]).strip().lower() == seat["family"]:
            print("cross-family rule: %s was produced by family %s; a review of it needs another family (this seat is %s)"
                  % (a.review_of, other["family"], seat["family"]))
            return 2
    import usage_guard
    level, msg = usage_guard.evaluate(cfg, rd, a.provider, model=a.model, tier=seat["tier"])
    if level >= 2 or (level == 1 and cfg["usage"].get("hold_on_warning")):
        print("usage guard: %s; not starting %s" % (msg, name))
        if not a.child:
            return 2
        os.makedirs(run_dir, exist_ok=True)
        existing = read_meta(run_dir) or {}
        ts_now = now()
        queued_at = existing.get("queued") or ts_now
        write_json(os.path.join(run_dir, "meta.json"), {
            "name": name, "provider": a.provider, "family": seat["family"], "queued": queued_at, "ended": ts_now,
            "exit": 2, "seat_seconds": 0, "refused": msg,
            "recovery": {"state": "refused at admission", "recorded": ts_now},
        })
        return 2
    if level == 1 and not a.child:
        print("usage guard warning: %s" % msg)

    if a.detach:
        os.makedirs(run_dir, exist_ok=True)
        # Write the initial queued placeholder BEFORE spawning; the child takes sole ownership of meta.json
        # afterwards so a late parent write can never clobber a fast child's finished record.
        write_json(os.path.join(run_dir, "meta.json"), {
            "name": name, "provider": a.provider, "family": seat["family"], "queued": now(), "pid": None,
        })
        argv = [sys.executable, os.path.abspath(__file__), "run", "--brief", os.path.abspath(a.brief),
                "--workdir", os.path.abspath(a.workdir), "--name", name, "--timeout", str(a.timeout), "--child", "--queue"]
        if a.role:
            argv += ["--role", a.role]
        else:
            argv += ["--provider", a.provider]
        # Forward --model / --effort ONLY when explicitly supplied by the caller so role-level family is preserved.
        if caller_model:
            argv += ["--model", caller_model]
        if caller_effort:
            argv += ["--effort", caller_effort]
        if a.review_of:
            argv += ["--review-of", a.review_of]
        if a.runs_dir:
            argv += ["--runs-dir", os.path.abspath(a.runs_dir)]
        with open(os.path.join(run_dir, "runner.log"), "a") as log:
            subprocess.Popen(argv, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True,
                             env=dict(os.environ, SWARM_CONFIG=os.path.abspath(swarmcfg.config_path() or "")) if swarmcfg.config_path() else None)
        print("started %s in the background; wait for it with: seat.py wait %s" % (name, name))
        return 0

    slot = acquire(os.path.join(rd, ".slots", a.provider), int(prov.get("max_concurrent", 1)))
    while slot is None and a.queue:
        time.sleep(5)
        slot = acquire(os.path.join(rd, ".slots", a.provider), int(prov.get("max_concurrent", 1)))
    if slot is None:
        print("no free slot for %s (max_concurrent %s); use --queue to wait" % (a.provider, prov.get("max_concurrent", 1))); return 3

    try:
        os.makedirs(run_dir, exist_ok=True)
        brief_file = os.path.join(run_dir, "brief.md")
        shutil.copyfile(a.brief, brief_file)
        result_file = os.path.join(run_dir, "result.md")
        ctx = {"brief_file": brief_file, "result_file": result_file, "workdir": os.path.abspath(a.workdir),
               "model": a.model, "effort": a.effort, "role": a.role or "", "run_dir": run_dir, "name": name,
               "repo": os.path.dirname(os.path.dirname(os.path.abspath(__file__)))}
        cmd = [fill(x, ctx) for x in prov["cmd"]]
        # Atomic re-evaluation and reservation under an admission lock after the slot opens.
        lock_path = os.path.join(rd, ".admission.lock")
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            live_cfg = swarmcfg.load()
            level, msg = usage_guard.evaluate(live_cfg, rd, a.provider, model=a.model, tier=seat["tier"])
            if level >= 2 or (level == 1 and live_cfg["usage"].get("hold_on_warning")):
                print("usage guard: %s; not starting %s" % (msg, name))
                existing = read_meta(run_dir) or {}
                ts_now = now()
                queued_at = existing.get("queued") or ts_now
                write_json(os.path.join(run_dir, "meta.json"), {
                    "name": name, "provider": a.provider, "family": seat["family"], "queued": queued_at, "ended": ts_now,
                    "exit": 2, "seat_seconds": 0, "refused": msg,
                    "recovery": {"state": "refused at admission", "recorded": ts_now},
                })
                return 2
            meta = {"name": name, "provider": a.provider, "family": seat["family"], "model": ctx["model"], "effort": a.effort,
                    "role": a.role, "tier": seat["tier"], "review_of": a.review_of,
                    "workdir": ctx["workdir"], "started": now(), "pid": os.getpid(), "brief_chars": os.path.getsize(brief_file)}
            write_json(os.path.join(run_dir, "cmd.json"), cmd)
            write_json(os.path.join(run_dir, "meta.json"), meta)
        finally:
            os.close(lock_fd)
        t0 = time.time()
        stdin = open(brief_file) if prov.get("stdin") == "brief" else subprocess.DEVNULL
        with open(os.path.join(run_dir, "stdout.log"), "w") as out:
            try:
                p = subprocess.Popen(cmd, cwd=ctx["workdir"], stdin=stdin, stdout=out, stderr=subprocess.STDOUT, start_new_session=True)
            except OSError as e:
                out.write("could not start %s: %s\n" % (cmd[0], e)); rc = 127; p = None
            if p:
                try:
                    rc = p.wait(timeout=a.timeout)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGTERM); time.sleep(2)
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    rc = 124
        if stdin is not subprocess.DEVNULL:
            stdin.close()
        if prov.get("result", "stdout") == "stdout" or not os.path.exists(result_file):
            shutil.copyfile(os.path.join(run_dir, "stdout.log"), result_file)
        meta.update(ended=now(), exit=rc, seat_seconds=round(time.time() - t0, 1), output_chars=os.path.getsize(result_file))
        write_json(os.path.join(run_dir, "meta.json"), meta)
        print("%s: exit %s after %.0fs; result %s" % (name, rc, meta["seat_seconds"], result_file))
        return rc
    finally:
        try:
            os.unlink(slot)
        except OSError:
            pass


def read_meta(run_dir):
    try:
        return json.load(open(os.path.join(run_dir, "meta.json")))
    except (OSError, ValueError):
        return None


def cmd_wait(a, cfg):
    run_dir = os.path.join(runs_dir(cfg, a.runs_dir), a.name)
    t0 = time.time()
    end = t0 + a.timeout
    while time.time() < end:
        m = read_meta(run_dir)
        if m is None and time.time() - t0 > 2:
            print("%s: no such run (it was never started, or was refused before starting)" % a.name); return 2
        if m and "ended" in m:
            print("%s: exit %s, %ss of seat time; result %s" % (a.name, m["exit"], m["seat_seconds"], os.path.join(run_dir, "result.md")))
            return int(m["exit"])
        if m and m.get("pid") and not alive(m["pid"]) and "ended" not in m:
            print("%s: runner died without finishing (see runner.log)" % a.name); return 1
        time.sleep(min(a.every, max(0.2, end - time.time())))
    print("%s: still running after %ds" % (a.name, a.timeout))
    return 124


def cmd_status(a, cfg):
    rd = runs_dir(cfg, a.runs_dir)
    names = [a.name] if a.name else sorted(x for x in os.listdir(rd) if not x.startswith("."))
    for n in names:
        m = read_meta(os.path.join(rd, n)) or {}
        state = "done" if "ended" in m else ("running" if alive(m.get("pid", 0)) else ("queued" if not m else "dead"))
        print("%-32s %-8s %-12s exit=%-4s seat=%ss started=%s" % (n, state, m.get("provider", "-"), m.get("exit", "-"),
                                                                 m.get("seat_seconds", "-"), m.get("started", "-")))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs-dir")
    sp = ap.add_subparsers(dest="cmd", required=True)
    r = sp.add_parser("run")
    r.add_argument("--role", help="a role from swarm.json roles: sets provider, model, effort and tier")
    r.add_argument("--provider"); r.add_argument("--brief", required=True); r.add_argument("--workdir", default=".")
    r.add_argument("--name"); r.add_argument("--model"); r.add_argument("--effort"); r.add_argument("--timeout", type=int, default=3 * 3600)
    r.add_argument("--review-of", metavar="RUN", help="this seat reviews RUN: refuse if RUN came from the same model family")
    r.add_argument("--detach", action="store_true"); r.add_argument("--queue", action="store_true")
    r.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    w = sp.add_parser("wait"); w.add_argument("name"); w.add_argument("--timeout", type=int, default=3 * 3600)
    w.add_argument("--every", type=float, default=10)
    s = sp.add_parser("status"); s.add_argument("name", nargs="?")
    sp.add_parser("providers"); sp.add_parser("roles")
    for p in (r, w, s):
        p.add_argument("--runs-dir", default=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    cfg = swarmcfg.load()
    if a.cmd == "roles":
        roles = {k: v for k, v in cfg.get("roles", {}).items() if isinstance(v, dict)}
        for k, v in sorted(roles.items(), key=lambda kv: (kv[1].get("tier", 9), kv[0])):
            print("tier %-2s %-18s provider=%-12s effort=%-7s model=%s" % (v.get("tier", "?"), k, v.get("provider", "?"),
                                                                           v.get("effort", "-"), v.get("model", "-")))
        return 0
    if a.cmd == "providers":
        for k, v in cfg["providers"].items():
            print("%-14s family=%-10s max_concurrent=%s cmd=%s" % (k, v.get("family", "?"), v.get("max_concurrent", 1), " ".join(v.get("cmd", []))))
        return 0
    return {"run": cmd_run, "wait": cmd_wait, "status": cmd_status}[a.cmd](a, cfg)


if __name__ == "__main__":
    sys.exit(main())
