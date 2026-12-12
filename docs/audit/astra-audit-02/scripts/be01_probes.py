"""Independent BE-01 probes: run ci_tests.run_suite on synthetic suites in a temp root."""
import json, sys, tempfile, shutil
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from tools import ci_tests

CASES = {
    "all_xpass_nonstrict": 'import pytest\n@pytest.mark.xfail(reason="k")\ndef test_a():\n    assert True\n',
    "xpass_strict": 'import pytest\n@pytest.mark.xfail(strict=True)\ndef test_a():\n    assert True\n',
    "teardown_error_after_pass": 'import pytest\n@pytest.fixture\ndef f():\n    yield\n    raise RuntimeError("td")\ndef test_a(f):\n    assert True\n',
    "setup_error": 'import pytest\n@pytest.fixture\ndef f():\n    raise RuntimeError("su")\ndef test_a(f):\n    pass\ndef test_b():\n    pass\n',
    "hard_crash_os_exit": 'import os\ndef test_ok():\n    pass\ndef test_crash():\n    os._exit(0)\n',
    "segfault": 'import ctypes\ndef test_ok():\n    pass\ndef test_crash():\n    ctypes.string_at(0)\n',
    "module_skip": 'import pytest\npytest.skip("mod", allow_module_level=True)\n',
    "xfail_run_false": 'import pytest\n@pytest.mark.xfail(run=False)\ndef test_a():\n    assert False\n',
    "one_pass_many_skip": 'import pytest\ndef test_ok():\n    pass\n' + ''.join(f'def test_s{i}():\n    pytest.skip("x")\n' for i in range(50)),
    "import_error": 'import does_not_exist_zz\ndef test_a():\n    pass\n',
    "sys_exit_zero_in_test": 'import sys\ndef test_ok():\n    pass\ndef test_exit():\n    sys.exit(0)\n',
    "keyboard_interrupt": 'def test_ok():\n    pass\ndef test_ki():\n    raise KeyboardInterrupt\n',
}
out = {}
for name, src in CASES.items():
    tmp = Path(tempfile.mkdtemp())
    (tmp / "tests").mkdir()
    f = tmp / "tests" / "test_sample.py"
    f.write_text(src)
    ci_tests.SUITES[name] = [str(f)]
    rc = ci_tests.run_suite(name, root=tmp)
    s = json.loads((tmp / "reports" / f"{name}-summary.json").read_text())
    out[name] = {"exit": rc, "verdict": s["verdict"], "pytest_rc": s["pytest_exit_code"], "counts": s["counts"]}
    shutil.rmtree(tmp)
print(json.dumps(out, indent=1))
