"""Fixed review inventory shared by the two isolated UD10 scripts."""
from collections import Counter
import json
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


def run(suite, out, selected):
    expected = {suite + ".test_" + name for name in METHODS[suite]}
    group = suite + "." + GROUP[suite]
    cases = (expected - {group}) | {group + "/" + name for name in ("releases", ".staging", "diagnostics")}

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
            self.rows.append((self.key(test), status))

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
            complete = (super().wasSuccessful() and not self.skipped and not self.expectedFailures
                        and methods == Counter(expected) == Counter(self.passed)
                        and seen == Counter(cases) and all(s == "PASS" for _, s in self.rows))
            return dict(scope="SELECTED" if selected else "FULL", complete=complete,
                        methods=self.started, results=self.rows, NOT_RUN=sorted(expected - methods.keys()),
                        missing=sorted(cases - seen.keys()),
                        unexpected=sorted((methods.keys() - expected) | (seen.keys() - cases)),
                        duplicate=sorted({k for counts in (methods, seen) for k in counts if counts[k] > 1}))

        def wasSuccessful(self):
            return self.report()["complete"]

        def stopTestRun(self):
            super().stopTestRun()
            data = json.dumps(self.report(), indent=2)
            self.stream.writeln(data)
            if out:
                (out / "result.json").write_text(data, encoding="utf-8")

    unittest.main(verbosity=2, testRunner=unittest.TextTestRunner(verbosity=2, resultclass=Result))
