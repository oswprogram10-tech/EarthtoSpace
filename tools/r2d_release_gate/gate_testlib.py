"""R2D-DPLUS-05 shared helpers for gate_tests_dplus05.py and codex_regression.py (loaded by path, not imported).

Every gate action runs as a separate `python -I` process; paused or killed actions run through gate_worker.py.
"""
import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time

LABEL = "F-111-R1-G2"


def sha_bytes(b):
    return hashlib.sha256(b).hexdigest()


def sha_file(p):
    with open(p, "rb") as f:
        return sha_bytes(f.read())


def jload(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def jdump(p, obj):
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def jbytes(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8")


def tree(d):
    out = {}
    if not os.path.isdir(d):
        return out
    for root, dirs, files in os.walk(d):
        for n in dirs + files:
            p = os.path.join(root, n)
            rel = os.path.relpath(p, d).replace(os.sep, "/")
            # R2D-DPLUS-06: a link (symlink or junction, possibly broken) is recorded as a link with its target and
            # never followed or hashed (a broken journal link made the Linux snapshot raise FileNotFoundError)
            if os.path.islink(p) or (hasattr(os.path, "isjunction") and os.path.isjunction(p)):
                out[rel] = f"link:{os.readlink(p)}"
            elif n in files:
                # the root lock file's byte 0 is locked while held (Windows refuses reads of a locked range):
                # record its presence and size only; its content carries no state
                out[rel] = f"lockfile:{os.path.getsize(p)}" if n == ".gate.lock" else sha_file(p)
    return out


def entries(d):
    return sorted(os.listdir(d)) if os.path.isdir(d) else []


class Env:
    """Paths of the package under test and helpers to run the gate."""

    def __init__(self, pkg, work):
        self.pkg = os.path.abspath(pkg)
        self.work = os.path.abspath(work)
        self.gate = os.path.join(self.pkg, "scripts", "release_gate_v2.py")
        self.worker = os.path.join(self.pkg, "scripts", "gate_worker.py")
        self.policy = os.path.join(self.pkg, "RELEASE_POLICY.json")
        self.inputs = os.path.join(self.pkg, "inputs")
        self.compiler = os.path.join(self.pkg, "compiler", "d_ref_compiler_claude.py")
        self.baselines = os.path.join(self.pkg, "baselines")
        self.base_ld = os.path.join(self.pkg, "release", "releases", LABEL)
        self.version = jload(os.path.join(self.base_ld, "CURRENT"))["version"]
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("D_GATE_TEST")}
        self.n = 0
        self.trace = []
        os.makedirs(self.work, exist_ok=True)

    def new_dir(self, name):
        d = os.path.join(self.work, name)
        if os.path.exists(d):
            shutil.rmtree(d)
        os.makedirs(d)
        return d

    def copy_root(self, name):
        """root holding a copy of the packaged release (CURRENT, JOURNAL.jsonl, the version folder)."""
        r = os.path.join(self.new_dir(name), "root")
        shutil.copytree(self.base_ld, os.path.join(r, "releases", LABEL))
        return r

    def build_args(self, root, label=LABEL, policy=None, inputs=None, extra=(), diagnostic=False):
        a = ["build", "--policy", policy or self.policy, "--inputs", inputs or self.inputs, "--compiler", self.compiler,
             "--baselines", self.baselines, "--root", root, "--label", label]
        return a + (["--diagnostic"] if diagnostic else []) + list(extra)

    def run(self, args, env_extra=None, timeout=300, tag=""):
        env = dict(self.env)
        env.update(env_extra or {})
        t0 = time.monotonic()
        p = subprocess.run([sys.executable, "-I", self.gate] + [str(x) for x in args], capture_output=True, text=True,
                           encoding="utf-8", env=env, timeout=timeout)
        dt = time.monotonic() - t0
        self.trace.append({"tag": tag, "argv": [str(x) for x in args], "exit": p.returncode, "seconds": round(dt, 3),
                           "output": (p.stdout + p.stderr)[-3000:]})
        return p.returncode, p.stdout + p.stderr, dt

    def build(self, root, **kw):
        tag = kw.pop("tag", "build")
        lt = kw.pop("lock_timeout", None)
        extra = list(kw.pop("extra", ()))
        if lt is not None:
            extra += ["--lock-timeout", str(lt)]
        return self.run(self.build_args(root, extra=extra, **kw), tag=tag)

    def verify(self, root, label=LABEL, policy="default", lock_timeout=None, tag="verify"):
        a = ["verify", "--root", root, "--label", label]
        if policy == "default":
            policy = self.policy
        if policy:
            a += ["--policy", policy]
        if lock_timeout is not None:
            a += ["--lock-timeout", str(lock_timeout)]
        return self.run(a, tag=tag)

    def recover(self, root, policy="default", lock_timeout=None, tag="recover"):
        """R2D-DPLUS-06: like verify(), the package policy is passed by default (FIX-06-01: restoring CURRENT needs a
        policy). A test of the no-policy path passes policy=None."""
        a = ["recover", "--root", root]
        if policy == "default":
            policy = self.policy
        if policy:
            a += ["--policy", policy]
        if lock_timeout is not None:
            a += ["--lock-timeout", str(lock_timeout)]
        return self.run(a, tag=tag)

    # ---- worker processes (pause, barrier, critical-section probe)
    def spawn(self, ctl, name, gate_args, pause=None, barrier=None, cs=None, attempt_flag=None, raise_at=None):
        cmd = [sys.executable, "-I", self.worker, "--gate", self.gate, "--ctl", ctl, "--name", name]
        if attempt_flag:
            cmd += ["--attempt-flag", attempt_flag]
        if raise_at:
            cmd += ["--raise-at", raise_at]
        if pause:
            cmd += ["--pause", pause]
        if barrier:
            cmd += ["--barrier", barrier]
        if cs:
            cmd += ["--cs", cs]
        cmd += ["--"] + [str(x) for x in gate_args]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                             env=self.env)
        p.t0 = time.monotonic()
        p.tag = name
        return p

    def wait_ready(self, ctl, name, proc, timeout=120):
        deadline = time.monotonic() + timeout
        flag = os.path.join(ctl, name + ".ready")
        while not os.path.exists(flag):
            if proc.poll() is not None:
                raise RuntimeError(f"{name} exited {proc.returncode} before its pause point: {proc.stdout.read()[-2000:]}")
            if time.monotonic() > deadline:
                raise RuntimeError(f"{name} never reached its pause point")
            time.sleep(0.02)

    def resume(self, ctl, name):
        open(os.path.join(ctl, name + ".resume"), "w").close()

    def finish(self, proc, timeout=300):
        out, _ = proc.communicate(timeout=timeout)
        self.trace.append({"tag": proc.tag, "argv": proc.args[-14:], "exit": proc.returncode,
                           "seconds": round(time.monotonic() - proc.t0, 3), "output": (out or "")[-3000:]})
        return proc.returncode, out or ""

    def kill(self, proc):
        proc.kill()  # TerminateProcess on Windows, SIGKILL on POSIX: no cleanup code runs in the gate
        out, _ = proc.communicate(timeout=60)
        self.trace.append({"tag": proc.tag + " (killed)", "argv": proc.args[-14:], "exit": proc.returncode,
                           "seconds": round(time.monotonic() - proc.t0, 3), "output": (out or "")[-3000:]})
        return proc.returncode

    # ---- second valid configuration for promotion tests (text-only edit, same matrix, test policy)
    def second_config(self, name="cfgB"):
        d = os.path.join(self.work, name)
        if os.path.isdir(d):
            return os.path.join(d, "inputs"), os.path.join(d, "policy_B.json")
        os.makedirs(d)
        inputs = os.path.join(d, "inputs")
        shutil.copytree(self.inputs, inputs)
        p = os.path.join(inputs, "D_AXIS_SPEC_G2.json")
        x = jload(p)
        x["test_only_note"] = "text-only edit used by the DPLUS-05 tests to produce a second valid version"
        jdump(p, x)
        pol = jload(self.policy)
        spec = pol["release_allowlist"][LABEL]
        spec["input_files"] = {r: sha_file(os.path.join(inputs, r)) for r in list_files(inputs)}
        pp = os.path.join(d, "policy_B.json")
        jdump(pp, pol)
        return inputs, pp

    def two_label_policy(self, name="cfg2L", second="AUDIT-SECOND"):
        """Test policy with a second releasable label. R2D-DPLUS-06: a policy v2 entry binds the approved outputs of
        its own label, and validation.log names the label, so the copy gets the binding of the second label
        (derived_label_binding); the tester authorises this test policy, the gate never derives it."""
        d = os.path.join(self.work, name)
        os.makedirs(d, exist_ok=True)
        pol = jload(self.policy)
        pol["release_allowlist"][second] = copy.deepcopy(pol["release_allowlist"][LABEL])
        pol["release_allowlist"][second]["approved_outputs"] = derived_label_binding(self.pkg, pol["release_allowlist"][LABEL],
                                                                                      second)
        pp = os.path.join(d, "policy_two_labels.json")
        jdump(pp, pol)
        return pp


def derived_label_binding(pkg, spec, label):
    """approved_outputs of a test label that copies the F-111-R1-G2 entry: the six label-free outputs keep their SHA;
    validation.log differs only in its first line 'label <id> mode release'. The bytes come from the packaged release
    and must match the binding of the trusted policy before anything is derived."""
    ld = os.path.join(pkg, "release", "releases", LABEL)
    v = jload(os.path.join(ld, "CURRENT"))["version"]
    raw = open(os.path.join(ld, v, "validation.log"), "rb").read()
    files = copy.deepcopy(spec["approved_outputs"]["files"])
    if hashlib.sha256(raw).hexdigest() != files["validation.log"]["sha256"]:
        raise RuntimeError("packaged validation.log differs from the policy binding")
    head = f"label {LABEL} mode release\n".encode()
    if not raw.startswith(head):
        raise RuntimeError("validation.log does not start with the label line")
    new = f"label {label} mode release\n".encode() + raw[len(head):]
    files["validation.log"] = {"sha256": hashlib.sha256(new).hexdigest(), "bytes": len(new)}
    return {"source": f"TEST ONLY: binding of {LABEL} with the validation.log label line set to {label}", "files": files}


def list_files(d):
    out = []
    for root, _, files in os.walk(d):
        for n in files:
            out.append(os.path.relpath(os.path.join(root, n), d).replace(os.sep, "/"))
    return sorted(out)


def current(root, label=LABEL):
    p = os.path.join(root, "releases", label, "CURRENT")
    try:
        return jload(p).get("version")
    except (OSError, ValueError, AttributeError):
        return None


def journal(root, label=LABEL):
    p = os.path.join(root, "releases", label, "JOURNAL.jsonl")
    if not os.path.isfile(p):
        return None
    return [json.loads(x)["version"] for x in open(p, encoding="ascii").read().splitlines()]


def versions(root, label=LABEL):
    ld = os.path.join(root, "releases", label)
    return sorted(n for n in entries(ld) if os.path.isdir(os.path.join(ld, n)))


def reseal(root, mutate, label=LABEL, journal_too=True, canonical=True, policy_file=None):
    """Rewrite the CURRENT version so that MANIFEST, COMPLETE, folder name, CURRENT (and the journal) agree with the
    mutated content: only the release contract itself can then refuse it. mutate(vdir, manifest_dict) edits files and
    may edit the manifest dict; manifest entries for missing files are dropped and every remaining entry re-hashed."""
    ld = os.path.join(root, "releases", label)
    ptr = jload(os.path.join(ld, "CURRENT"))
    v = os.path.join(ld, ptr["version"])
    m = jload(os.path.join(v, "MANIFEST.json"))
    mutate(v, m)
    if policy_file:
        m["policy_sha256"] = sha_file(policy_file)
        im = jload(os.path.join(v, "INPUT_MANIFEST.json"))
        im["policy_sha256"] = m["policy_sha256"]
        with open(os.path.join(v, "INPUT_MANIFEST.json"), "wb") as f:
            f.write(jbytes(im))
    keep = []
    names = set(os.listdir(v))  # exact names (a case-insensitive file system must not merge R4_PAIRS.csv into r4_pairs.csv)
    for e in m["files"]:
        flag = e.get("_keep")
        e = {k: x for k, x in e.items() if k != "_keep"}
        p = e.get("path")
        if isinstance(p, str) and p in names and os.path.isfile(os.path.join(v, p)):
            b = open(os.path.join(v, p), "rb").read()
            keep.append(dict(e, sha256=sha_bytes(b), bytes=len(b)))
        elif flag:
            keep.append(e)
    m["files"] = keep
    raw = jbytes(m)
    with open(os.path.join(v, "MANIFEST.json"), "wb") as f:
        f.write(raw)
    d = sha_bytes(raw)
    with open(os.path.join(v, "COMPLETE"), "w", encoding="ascii", newline="\n") as f:
        f.write(d + "\n")
    newv = os.path.join(ld, d[:16])
    os.rename(v, newv)
    newptr = {"label": label, "version": d[:16], "manifest_sha256": d, "status": ptr["status"]}
    if canonical:
        with open(os.path.join(ld, "CURRENT"), "wb") as f:
            f.write(jbytes(newptr))
    else:  # Codex's save_json form
        with open(os.path.join(ld, "CURRENT"), "w", encoding="utf-8") as f:
            f.write(json.dumps(newptr, ensure_ascii=False, indent=2) + "\n")
    if journal_too:
        jp = os.path.join(ld, "JOURNAL.jsonl")
        lines = open(jp, encoding="ascii").read().splitlines()
        last = json.loads(lines[-1])
        rec = {"seq": last["seq"] + 1, "event": "CURRENT_SET", "label": label, "version": d[:16], "manifest_sha256": d,
               "prev_version": last["version"], "prev_record_sha256": sha_bytes(lines[-1].encode("ascii"))}
        lines.append(json.dumps(rec, sort_keys=True, separators=(",", ":"), ensure_ascii=True))
        with open(jp, "w", encoding="ascii", newline="\n") as f:
            f.write("\n".join(lines) + "\n")
    return d[:16]


def make_link_dir(target, link):
    """directory link: junction on Windows (no privilege needed), symlink elsewhere. Returns the kind or None."""
    if os.name == "nt":
        try:
            import _winapi
            _winapi.CreateJunction(target, link)
            return "junction"
        except (OSError, AttributeError):
            return None
    try:
        os.symlink(target, link, target_is_directory=True)
        return "symlink"
    except OSError:
        return None


def make_link_file(target, link):
    try:
        os.symlink(target, link)
        return "symlink"
    except (OSError, NotImplementedError):
        return None
