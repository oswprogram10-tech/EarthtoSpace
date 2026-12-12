"""Linux controls: python -IB gate_tests_a17.py PKG NEW_EVIDENCE_DIR."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def main(pkg, out):
    out.mkdir(parents=True)
    source = Path(__file__).resolve().parent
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
            with dest.with_suffix(".log").open("wb") as log:
                proc = subprocess.run([*cmd, pkg, dest, *args], stdout=log, stderr=subprocess.STDOUT,
                                      timeout=180)
            data = json.loads((dest / "result.json").read_text())
            statuses = [status for key, status in data["results"]]
            reason = {
                "full": len(data["methods"]) == 9 and statuses == ["PASS"] * 11,
                "no_wait": statuses.count("FAIL") == 2,
                "early": "broken lock continuity" in dest.with_suffix(".log").read_text(),
                "seeded": "pre-existing alias" in dest.with_suffix(".log").read_text(),
                "skip": statuses.count("SKIP") == 1,
                "error": statuses.count("ERROR") == 1,
                "missing": data["missing"] == ["Extra.test_listing_denied_real/.staging"],
                "duplicate": data["duplicate"] == ["Extra.test_listing_denied_real/.staging"],
                "selected": len(data["NOT_RUN"]) == 8 and statuses == ["PASS"],
                "duplicate_method": data["duplicate"] == ["Extra.test_contention_clean"],
            }[name]
            print(name, proc.returncode, statuses, flush=True)
            if not reason or proc.returncode != int(name != "full") or data["complete"] != (name == "full"):
                raise AssertionError(name)


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
