"""Maintenance example for the single-version DPLUS-10 fixture. Never publishes.

Run with python -IB verify_candidate.py ROOT POLICY. Only a complete, fresh
verify transcript for this pinned candidate can pass. New formats, notes or
additional versions require manual review. No return code grants deployment.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys

LABEL = "F-111-R1-G2"
VERSION = "d5c7cea1c6a65f0f"
POLICY = "d70ac924b48352f60b11a47466160c1eb24b8c9cb45f0a064555cf7577454bc6"
EXPECTED = (
    f"VERIFY {LABEL}: CURRENT {VERSION} OK\n"
    f"  levels: structure+integrity OK; approval APPROVED; policy sha256 {POLICY}\n"
    f"  version {VERSION}: valid; approval APPROVED (CURRENT)\n"
)


def verdict(rc, stdout, stderr):
    if rc == 7:
        for reason in ("V-COLLISION", "V-IDENTITY"):
            if stdout.startswith(f"VERIFY {LABEL}: FAILED {reason} "):
                return reason
        return "FAILED"
    if rc != 0:
        return {8: "LOCK_TIMEOUT", 6: "EXEC_ERROR"}.get(rc, "FAILED")
    if "NOT_CHECKED" in stdout:
        return "NOT_CHECKED"
    return "PASS" if stdout == EXPECTED and not stderr else "REVIEW"


def verify(root, policy, timeout=70):
    gate = Path(__file__).with_name("release_gate_v2.py")
    cmd = [sys.executable, "-IB", str(gate), "verify", "--root", str(root),
           "--label", LABEL, "--lock-timeout", "1"]
    if policy is not None:
        cmd.extend(["--policy", str(policy)])
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        return dict(rc=None, decision="TIMEOUT", stdout=(exc.stdout or b"").decode(errors="replace"),
                    stderr=(exc.stderr or b"").decode(errors="replace"))
    except (OSError, UnicodeError) as exc:
        return dict(rc=None, decision="EXEC_ERROR", stdout="", stderr=str(exc))
    return dict(rc=p.returncode, decision=verdict(p.returncode, p.stdout, p.stderr),
                stdout=p.stdout, stderr=p.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root")
    parser.add_argument("policy")
    args = parser.parse_args()
    result = verify(args.root, args.policy)
    print(json.dumps(result))
    if result["decision"] == "PASS":
        return 0
    return result["rc"] if result["rc"] in (6, 7, 8) else 1


if __name__ == "__main__":
    sys.exit(main())
