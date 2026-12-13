"""Fixed review inventory shared by the two isolated UD10 scripts."""
from collections import Counter
import hashlib
import json
import os
import tempfile
import uuid
from pathlib import Path
import unittest

METHODS = {
    "Extra": """alias_identity_unknown requested_spelling_unexaminable same_spelling_staging
        same_spelling_diagnostics unrelated_hard_link listing_denied_real root_listing_denied_real
        alias_added_while_waiting contention_clean""".split(),
    "Verify": """clean staging diagnostics distinct_releases lowercase_on_disk same_object_transitive
        policy_only neighbor lstat no_identity listing inconsistent_listing root_only
        policy_and_layout_first timeout_first external_alias_during_check""".split(),
}
GROUP = {"Extra": "test_listing_denied_real", "Verify": "test_listing"}


def inventory(suite):
    expected = {suite + ".test_" + name for name in METHODS[suite]}
    group = suite + "." + GROUP[suite]
    cases = (expected - {group}) | {group + "/" + name for name in ("releases", ".staging", "diagnostics")}
    return expected, group, cases


def publish(out, report):
    """Read back both the staged and published bytes before issuing a receipt."""
    data = json.dumps(report, indent=2, allow_nan=False)
    raw = data.encode("utf-8")
    dest = out / "result.json"
    if os.path.lexists(dest):
        raise FileExistsError(dest)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        staged = Path(tmp) / dest.name
        staged.write_text(data, encoding="utf-8", newline="\n")
        if staged.read_bytes() != raw:
            raise ValueError("incomplete staged result")
        staged.replace(dest)
    actual = dest.read_bytes()
    parsed = json.loads(actual)
    if actual != raw or parsed != report:
        raise ValueError("published result differs from execution")
    return "UD10-SHA256 " + hashlib.sha256(actual).hexdigest()


def consume(dest, suite, run_id, returncode, transcript, *, control="full"):
    """Validate one fresh child against its launch receipt and exact control outcome."""
    raw = (dest / "result.json").read_bytes()
    data = json.loads(raw)
    receipts = [line for line in transcript.splitlines() if line.startswith(b"UD10-SHA256 ")]
    if receipts != [b"UD10-SHA256 " + hashlib.sha256(raw).hexdigest().encode()]:
        raise ValueError("missing receipt or result changed after publication")
    if not run_id or data["run_id"] != run_id or data["suite"] != suite:
        raise ValueError("wrong execution")
    methods, group, cases = inventory(suite)
    wanted = Counter(methods)
    rows = Counter((case, "PASS") for case in cases)
    selected = control in ("selected", "duplicate_method")
    alias = "Extra.test_alias_added_while_waiting"
    clean = "Extra.test_contention_clean"
    staging = group + "/.staging"
    missing, duplicate = [], []
    if control != "full" and suite != "Extra":
        raise ValueError(control)
    if selected:
        count = 1 if control == "selected" else 2
        wanted = Counter({clean: count})
        rows = Counter({(clean, "PASS"): count})
        missing = sorted(cases - {clean})
        if count == 2:
            duplicate = [clean]
    elif control == "missing":
        del rows[staging, "PASS"]
        missing = [staging]
    elif control == "duplicate":
        rows[staging, "PASS"] += 1
        duplicate = [staging]
    elif control != "full":
        failures = {
            "no_wait": [alias, clean], "early": [alias], "seeded": [alias],
            "error": ["Extra.test_alias_identity_unknown"],
            "skip": ["Extra.test_alias_identity_unknown"],
        }
        for case in failures[control]:
            del rows[case, "PASS"]
            rows[case, control.upper() if control in ("skip", "error") else "FAIL"] += 1
    success = control == "full"
    if (not isinstance(data["methods"], list) or not isinstance(data["results"], list)
            or not all(isinstance(row, list) and len(row) == 2 for row in data["results"])):
        raise ValueError("invalid result inventory")
    if (returncode != int(not success) or data["complete"] is not success
            or data["scope"] != ("SELECTED" if selected else "FULL")
            or Counter(data["methods"]) != wanted or Counter(map(tuple, data["results"])) != rows
            or data["NOT_RUN"] != sorted(methods - wanted.keys()) or data["unexpected"] != []
            or data["missing"] != missing or data["duplicate"] != duplicate):
        raise ValueError(f"execution/result mismatch: {control}")
    return data


def run(suite, out, selected):
    expected, group, cases = inventory(suite)
    run_id = os.environ.get("UD10_RUN_ID") or uuid.uuid4().hex

    class Result(unittest.TextTestResult):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.started = []
            self.passed = []
            self.rows = []

        def key(self, test):
            if isinstance(test, unittest.TestCase) and hasattr(test, "test_case"):
                params = test.params
                namespace = params["namespace"] if suite == "Extra" else Path(params["directory"]).name
                return self.key(test.test_case) + "/" + namespace
            return test.id().removeprefix("__main__.")

        def startTest(self, test):
            self.started.append(self.key(test))
            super().startTest(test)

        def record(self, test, status):
            self.rows.append([self.key(test), status])

        def addSuccess(self, test):
            self.passed.append(self.key(test))
            if self.key(test) != group:
                self.record(test, "PASS")
            super().addSuccess(test)

        def addSkip(self, test, reason):
            self.record(test, "SKIP")
            super().addSkip(test, reason)

        def addError(self, test, err):
            self.record(test, "ERROR")
            super().addError(test, err)

        def addFailure(self, test, err):
            self.record(test, "FAIL")
            super().addFailure(test, err)

        def addSubTest(self, test, subtest, err):
            status = "PASS" if err is None else (
                "FAIL" if issubclass(err[0], test.failureException) else "ERROR")
            self.record(subtest, status)
            super().addSubTest(test, subtest, err)

        def report(self):
            methods = Counter(self.started)
            seen = Counter(key for key, status in self.rows)
            complete = (not selected and super().wasSuccessful() and not self.skipped and not self.expectedFailures
                        and methods == Counter(expected) == Counter(self.passed)
                        and seen == Counter(cases) and all(s == "PASS" for _, s in self.rows))
            return dict(suite=suite, run_id=run_id, scope="SELECTED" if selected else "FULL", complete=complete,
                        methods=self.started, results=self.rows, NOT_RUN=sorted(expected - methods.keys()),
                        missing=sorted(cases - seen.keys()),
                        unexpected=sorted((methods.keys() - expected) | (seen.keys() - cases)),
                        duplicate=sorted({k for counts in (methods, seen) for k in counts if counts[k] > 1}))

        def wasSuccessful(self):
            return self.report()["complete"]

        def stopTestRun(self):
            super().stopTestRun()
            report = self.report()
            if out:
                self.stream.writeln(publish(out, report))
            self.stream.writeln(json.dumps(report, indent=2))

    unittest.main(verbosity=2, testRunner=unittest.TextTestRunner(verbosity=2, resultclass=Result))
