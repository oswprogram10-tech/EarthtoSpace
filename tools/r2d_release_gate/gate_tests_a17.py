"""Linux controls: python -IB gate_tests_a17.py PKG NEW_EVIDENCE_DIR."""
import os
import runpy
import uuid
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def main(pkg, out):
    out.mkdir(parents=True)
    source = Path(__file__).resolve().parent
    consume = runpy.run_path(str(source / "ud10_result.py"))["consume"]
    extra = source / "gate_tests_ud10_extra.py"
    original = extra.read_text(encoding="utf-8")
    listing = '("releases", "diagnostics", ".staging")'
    method = "def test_alias_identity_unknown(self):"
    alias = "alias.mkdir()\n                        added ="
    cases = [
        ("full", "", "", []),
        ("no_wait", "", "", ["--after-release"]),
        ("early", alias, "fcntl.flock(fd, fcntl.LOCK_UN)\n                        " + alias, []),
        ("seeded", "before = self.snapshot()\n        trace", "if alias is not None:\n"
         "            alias.mkdir()\n        before = self.snapshot()\n        trace", []),
        ("skip", method, method + '\n        self.skipTest("control")', []),
        ("error", method, method + '\n        raise RuntimeError("control")', []),
        ("missing", listing, '("releases", "diagnostics")', []),
        ("duplicate", listing, '("releases", "diagnostics", ".staging", ".staging")', []),
        ("selected", "", "", ["Extra.test_contention_clean"]),
        ("duplicate_method", "", "", ["Extra.test_contention_clean"] * 2),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / extra.name
        shutil.copy(source / "ud10_result.py", tmp)
        for name, old, new, args in cases:
            if old and original.count(old) != 1:
                raise ValueError(old)
            script.write_text(original.replace(old, new) if old else original, encoding="utf-8")
            dest = out / name
            cmd = [sys.executable, "-IB", str(script)]
            if name == "no_wait":
                cmd.extend(args)
                args = []
            run_id = uuid.uuid4().hex
            proc = subprocess.run([*cmd, pkg, dest, *args], stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=180,
                                  env=dict(os.environ, UD10_RUN_ID=run_id))
            dest.with_suffix(".log").write_bytes(proc.stdout)
            data = consume(dest, "Extra", run_id, proc.returncode, proc.stdout, control=name)
            reason = {"early": b"broken lock continuity", "seeded": b"pre-existing alias"}
            if name in reason and reason[name] not in proc.stdout:
                raise AssertionError(name)
            print(name, proc.returncode, data["results"], flush=True)


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
