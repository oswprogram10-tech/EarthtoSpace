"""Installer foundation: the install / three starts / uninstall / reinstall probe logic, run here with a fake installer.

The real Windows run is NOT done by these tests (Linux has no Inno Setup and no installed EXE). They prove the probe's own
logic: what it runs, what it compares, and that it reports FAIL / NOT_RUN honestly. A real PASS needs the Windows CI job."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from build import installer_selftest as st
from tools import ci_installer_probe as probe

ROOT = Path(__file__).resolve().parents[1]


def _remove_installed(install_dir: Path) -> None:
    """What Inno's uninstaller does: remove the files the installer placed, then the folder only if it is empty."""
    for name in (probe.EXE_NAME, probe.UNINSTALLER, "STAGE_MANIFEST.json"):
        (install_dir / name).unlink(missing_ok=True)
    try:
        install_dir.rmdir()
    except OSError:
        pass


class Fake:
    """A pretend installer and installed EXE. The 'EXE' runs the real self-test in this process."""

    def __init__(self, monkeypatch, tmp_path, *, bad_uninstall=False, install_code=0, hang_exe=False, tamper_start=None, no_manifest=False, stray_cache=False, at_reinstall=None):
        self.mp, self.tmp = monkeypatch, tmp_path
        self.bad_uninstall, self.install_code, self.hang_exe, self.tamper_start, self.no_manifest = bad_uninstall, install_code, hang_exe, tamper_start, no_manifest
        self.stray_cache, self.envs = stray_cache, []
        self.at_reinstall, self.installs = at_reinstall, 0  # a function(user_data: Path) run when the installer is run the SECOND time
        self.calls: list[list[str]] = []

    def run(self, cmd, cwd, env, timeout):
        self.calls.append(cmd)
        if Path(cmd[0]).name == probe.UNINSTALLER:
            install_dir = Path(cmd[0]).parent
            _remove_installed(install_dir)
            if self.bad_uninstall:  # a broken uninstaller that also deletes the player's folder
                shutil.rmtree(Path(self.user_data), ignore_errors=True)
            return 0
        if self.install_code != 0:
            return self.install_code
        install_dir = Path(next(a for a in cmd if a.startswith("/DIR="))[5:])
        install_dir.mkdir(parents=True, exist_ok=True)
        self.installs += 1
        if self.installs == 2 and self.at_reinstall is not None:  # what a misbehaving reinstall could do to the player's files
            self.at_reinstall(Path(self.user_data))
        (install_dir / probe.EXE_NAME).write_bytes(b"exe")
        (install_dir / probe.UNINSTALLER).write_bytes(b"unins")
        if not self.no_manifest:
            (install_dir / "STAGE_MANIFEST.json").write_text("{}", encoding="utf-8")
        return 0

    def run_exe(self, exe, cwd, env, timeout):
        if self.hang_exe:
            return None
        self.user_data = env["EARTHTOSPACE_USER_DATA"]
        self.envs.append(dict(env))
        if self.stray_cache:  # a program that writes its Numba cache beside its own files
            (Path(exe).parent / "numba_cache").mkdir(exist_ok=True)
            (Path(exe).parent / "numba_cache" / "x.nbi").write_bytes(b"i")
        self.mp.setattr(st, "install_root", lambda: Path(exe).parent)  # a packaged EXE reports its own folder as the install folder
        self.mp.chdir(cwd)
        code = st.run_selftest(dict(env))
        if self.tamper_start and env[st.ENV_FLAG] == self.tamper_start:  # the EXE 'passes' but wrecks a file from an earlier start
            (Path(self.user_data) / "saves" / "sentinel.sgs").write_bytes(b"wrecked")
        return code


def _probe(fake, tmp_path, timeout=5.0, **kw):
    # packaged=False: the fake EXE runs the source self-test in this process, so its report is not a packaged one (acceptance R4)
    p = probe.Probe(Path("EarthtoSpace_Setup_test.exe"), tmp_path / "work", fake.run, fake.run_exe, timeout, packaged=False, **kw)
    fake.user_data = p.user_data
    return p


def _verdicts(results):
    return {r["case"]: r["verdict"] for r in results}


def test_full_lifecycle_passes_and_keeps_every_player_file(monkeypatch, tmp_path):
    fake = Fake(monkeypatch, tmp_path)
    p = _probe(fake, tmp_path)
    results = p.execute()
    assert _verdicts(results) == {c: "PASS" for c in ("I1-install", "S1-start-1-foreign-cwd", "S2-start-2-exe-dir-cwd", "S3-start-3-odd-path-cwd",
                                                      "U1-uninstall", "R1-reinstall", "S4-start-4-after-reinstall")}
    assert probe.aggregate([r["verdict"] for r in results]) == "PASS"
    ud = p.user_data
    assert (ud / "saves" / "sentinel.sgs").is_file() and (ud / "saves" / "start_4.sgs").is_file()  # the save from before the uninstall still loads
    assert (p.install_dir / probe.EXE_NAME).exists()  # reinstalled: the app is back
    s1 = next(r for r in results if r["case"].startswith("S1")); s2 = next(r for r in results if r["case"].startswith("S2")); s3 = next(r for r in results if r["case"].startswith("S3"))
    assert s1["cwd"].endswith("foreign cwd") and s2["cwd"] == str(p.install_dir) and "경로" in s3["cwd"]  # the three cwd cases


def test_install_and_uninstall_commands_are_silent_per_user_and_isolated():
    cmd = probe.install_command(Path("S.exe"), Path("C:/t/inst dir"), Path("C:/t/i.log"))
    assert {"/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER"} <= set(cmd) and any(a.startswith("/DIR=") for a in cmd)
    assert not any("Program Files" in a for a in cmd)
    un = probe.uninstall_command(Path("C:/t/inst"))
    assert Path(un[0]).name == probe.UNINSTALLER and "/VERYSILENT" in un


def test_an_uninstaller_that_removes_player_files_is_a_fail_and_stops_the_rest(monkeypatch, tmp_path):
    fake = Fake(monkeypatch, tmp_path, bad_uninstall=True)
    v = _verdicts(_probe(fake, tmp_path).execute())
    assert v["U1-uninstall"] == "FAIL" and v["R1-reinstall"] == "NOT_RUN" and v["S4-start-4-after-reinstall"] == "NOT_RUN"
    assert v["S1-start-1-foreign-cwd"] == "PASS"


def test_a_start_that_damages_earlier_user_data_is_a_fail(monkeypatch, tmp_path):
    fake = Fake(monkeypatch, tmp_path, tamper_start="2")
    v = _verdicts(_probe(fake, tmp_path).execute())
    assert v["S1-start-1-foreign-cwd"] == "PASS"
    assert v["S2-start-2-exe-dir-cwd"] == "FAIL"  # its own self-test passed, but the probe sees the sentinel save changed during this start
    assert v["S3-start-3-odd-path-cwd"] == "FAIL"  # and the next start's self-test finds the save damaged
    assert v["U1-uninstall"] == "NOT_RUN" and v["R1-reinstall"] == "NOT_RUN"


def test_failed_install_means_nothing_else_is_judged(monkeypatch, tmp_path):
    v = _verdicts(_probe(Fake(monkeypatch, tmp_path, install_code=5), tmp_path).execute())
    assert v["I1-install"] == "FAIL" and all(x == "NOT_RUN" for k, x in v.items() if k != "I1-install")


def test_package_without_the_stage_manifest_is_not_accepted(monkeypatch, tmp_path):
    v = _verdicts(_probe(Fake(monkeypatch, tmp_path, no_manifest=True), tmp_path).execute())
    assert v["I1-install"] == "FAIL"


def test_a_hung_exe_is_not_run_never_pass(monkeypatch, tmp_path):
    results = _probe(Fake(monkeypatch, tmp_path, hang_exe=True), tmp_path).execute()
    v = _verdicts(results)
    assert v["S1-start-1-foreign-cwd"] == "NOT_RUN" and probe.aggregate(list(v.values())) == "NOT_RUN"


def test_missing_report_is_a_fail_not_a_pass(monkeypatch, tmp_path):
    fake = Fake(monkeypatch, tmp_path)
    fake.run_exe = lambda exe, cwd, env, timeout: 0  # exits 0 but writes no self-test report
    v = _verdicts(_probe(fake, tmp_path).execute())
    assert v["S1-start-1-foreign-cwd"] == "FAIL"


def test_helpers(tmp_path):
    a = tmp_path / "a"
    a.mkdir()
    (a / "x").write_bytes(b"1")
    (a / "d").mkdir()
    (a / "d" / "y").write_bytes(b"2")
    before = probe.tree_hashes(a)
    (a / "z").write_bytes(b"new files are allowed")
    assert probe.compare_trees(before, probe.tree_hashes(a)) == []
    (a / "x").write_bytes(b"changed")
    (a / "d" / "y").unlink()
    assert sorted(probe.compare_trees(before, probe.tree_hashes(a))) == ["changed: x", "deleted: d/y"]
    assert probe.tree_hashes(tmp_path / "nowhere") == {}
    assert probe.aggregate(["PASS", "NOT_RUN"]) == "NOT_RUN" and probe.aggregate(["PASS", "FAIL", "NOT_RUN"]) == "FAIL" and probe.aggregate(["PASS"]) == "PASS"


@pytest.mark.skipif(os.name == "nt", reason="checks the non-Windows answer")
def test_on_other_systems_the_probe_reports_not_run(tmp_path, capsys):
    out = tmp_path / "rep"
    assert probe.main(["--setup", str(tmp_path / "S.exe"), "--out", str(out)]) == probe.EXIT_NOT_RUN
    rep = json.loads((out / "installer-probe.json").read_text(encoding="utf-8"))
    assert rep["overall"] == "NOT_RUN" and rep["results"][0]["verdict"] == "NOT_RUN" and "Windows only" in rep["results"][0]["reason"]
    assert (out / "installer-probe-junit.xml").is_file()


def test_portable_mode_runs_the_three_starts_without_any_installer(monkeypatch, tmp_path):
    dist = tmp_path / "dist app"
    dist.mkdir()
    (dist / probe.EXE_NAME).write_bytes(b"exe")
    fake = Fake(monkeypatch, tmp_path)
    p = _probe(fake, tmp_path)
    results = p.execute_portable(dist)
    assert _verdicts(results) == {"P1-start-1-foreign-cwd": "PASS", "P2-start-2-exe-dir-cwd": "PASS", "P3-start-3-odd-path-cwd": "PASS"}
    assert fake.calls == []  # no installer or uninstaller was run
    assert results[1]["cwd"] == str(dist)


def test_portable_mode_without_the_exe_is_a_fail(monkeypatch, tmp_path):
    fake = Fake(monkeypatch, tmp_path)
    results = _probe(fake, tmp_path).execute_portable(tmp_path / "empty")
    assert _verdicts(results) == {"P0-package": "FAIL"}


def test_exactly_one_of_setup_or_dist_is_required(tmp_path):
    with pytest.raises(SystemExit) as e1:
        probe.main(["--out", str(tmp_path)])
    with pytest.raises(SystemExit) as e2:
        probe.main(["--setup", "a.exe", "--dist", "d", "--out", str(tmp_path)])
    assert e1.value.code == 2 and e2.value.code == 2


def test_a_late_self_deleting_uninstaller_is_waited_for_before_the_reinstall(monkeypatch, tmp_path):
    """Windows CI defect (R1): Inno's uninstaller removes unins000.exe from a helper process AFTER it exits; reinstalling at once raced with it."""
    import threading

    fake = Fake(monkeypatch, tmp_path)
    plain_run = fake.run

    def run(cmd, cwd, env, timeout):
        if Path(cmd[0]).name != probe.UNINSTALLER:
            return plain_run(cmd, cwd, env, timeout)
        install_dir = Path(cmd[0]).parent
        (install_dir / probe.EXE_NAME).unlink()  # the program is gone at once ...
        threading.Timer(1.0, lambda: _remove_installed(install_dir)).start()  # ... the uninstaller's own files a moment later
        return 0

    fake.run = run
    v = _verdicts(_probe(fake, tmp_path, uninstall_wait=10.0).execute())
    assert v["U1-uninstall"] == "PASS" and v["R1-reinstall"] == "PASS" and v["S4-start-4-after-reinstall"] == "PASS"


def test_an_uninstaller_that_never_finishes_cleaning_up_is_a_fail_with_a_listing(monkeypatch, tmp_path):
    fake = Fake(monkeypatch, tmp_path)
    plain_run = fake.run

    def run(cmd, cwd, env, timeout):
        if Path(cmd[0]).name == probe.UNINSTALLER:
            (Path(cmd[0]).parent / probe.EXE_NAME).unlink()  # leaves unins000.exe behind
            return 0
        return plain_run(cmd, cwd, env, timeout)

    fake.run = run
    results = _probe(fake, tmp_path, uninstall_wait=1.0).execute()
    u1 = next(r for r in results if r["case"] == "U1-uninstall")
    assert u1["verdict"] == "FAIL" and "unins000.exe" in u1["reason"] and "STAGE_MANIFEST.json" in u1["reason"]
    assert next(r for r in results if r["case"] == "R1-reinstall")["verdict"] == "NOT_RUN"


def test_setup_logs_are_kept_for_diagnosis(monkeypatch, tmp_path):
    fake = Fake(monkeypatch, tmp_path)
    plain_run = fake.run

    def run(cmd, cwd, env, timeout):
        for a in cmd:
            if a.startswith("/LOG="):
                Path(a[5:]).write_text("setup log text", encoding="utf-8")
        return plain_run(cmd, cwd, env, timeout)

    fake.run = run
    keep = tmp_path / "reports"
    _probe(fake, tmp_path, keep_logs=keep).execute()
    assert sorted(p.name for p in keep.iterdir()) == ["I1-install.log", "R1-reinstall.log", "selftest-separate-S1-start-1-foreign-cwd.json", "selftest-separate-S2-start-2-exe-dir-cwd.json",
                                                      "selftest-separate-S3-start-3-odd-path-cwd.json", "selftest-separate-S4-start-4-after-reinstall.json"]  # r4: the raw self-test reports are evidence too


# ------------------------------------------------------------ overlapping user-data and install folders, dummy mod sentinel


@pytest.mark.parametrize("layout", ["inside", "contains"])
def test_overlapping_layouts_keep_every_player_file_and_the_dummy_mod(monkeypatch, tmp_path, layout):
    fake = Fake(monkeypatch, tmp_path)
    p = _probe(fake, tmp_path, layout=layout)
    results = p.execute(short=True)
    assert _verdicts(results) == {"I1-install": "PASS", "S1-start-1-foreign-cwd": "PASS", "U1-uninstall": "PASS", "R1-reinstall": "PASS",
                                  "S4-start-4-after-reinstall": "PASS"}  # short sequence: no S2/S3
    # the layouts really overlap, as intended
    if layout == "inside":
        assert p.user_data.is_relative_to(p.install_dir)
    else:
        assert p.install_dir.is_relative_to(p.user_data)
    for rel in probe.MOD_SENTINELS:
        assert (p.user_data / rel).is_file()
    u1 = next(r for r in results if r["case"] == "U1-uninstall")["reason"]
    assert layout in u1 and "dummy mod sentinel (2 files)" in u1
    assert (p.install_dir / probe.EXE_NAME).exists()  # reinstalled over / beside the player's files


@pytest.mark.parametrize("layout", ["inside", "contains"])
def test_an_uninstaller_that_wipes_the_overlapping_folder_is_caught_by_the_mod_sentinel_too(monkeypatch, tmp_path, layout):
    fake = Fake(monkeypatch, tmp_path, bad_uninstall=True)
    v = _verdicts(_probe(fake, tmp_path, layout=layout).execute(short=True))
    assert v["U1-uninstall"] == "FAIL" and v["R1-reinstall"] == "NOT_RUN"


def test_snapshot_ignores_the_program_files_that_live_inside_the_user_folder(monkeypatch, tmp_path):
    p = _probe(Fake(monkeypatch, tmp_path), tmp_path, layout="contains")
    p.install_dir.mkdir(parents=True)
    (p.install_dir / "EarthtoSpace.exe").write_bytes(b"program")
    (p.user_data / "saves").mkdir(parents=True)
    (p.user_data / "saves" / "a.sgs").write_bytes(b"save")
    assert list(p._snap()) == ["saves/a.sgs"]  # a program file that an uninstall removes is not 'player data lost'


def test_unknown_layout_is_refused(tmp_path):
    with pytest.raises(ValueError):
        probe.Probe(Path("S.exe"), tmp_path, lambda *a: 0, lambda *a: 0, layout="sideways")


@pytest.mark.skipif(os.name == "nt", reason="checks the non-Windows answer (on Windows the probe would look for the real setup file)")
def test_cli_accepts_layout_and_short_and_names_the_report_by_layout(tmp_path):
    out = tmp_path / "rep"
    rc = probe.main(["--setup", str(tmp_path / "S.exe"), "--out", str(out), "--layout", "inside", "--short"])
    assert rc == probe.EXIT_NOT_RUN  # non-Windows answer, but the arguments were accepted
    rep = json.loads((out / "installer-probe-inside.json").read_text(encoding="utf-8"))
    assert rep["layout"] == "inside" and rep["short"] is True


# ------------------------------------------------------------ r3: installed bytes == audited payload, no cache beside the program


def _payload_list(tmp_path, exe=b"exe", manifest=b"{}"):
    import hashlib

    lst = tmp_path / "payload-files.sha256"
    lst.write_text(f"{hashlib.sha256(exe).hexdigest()}  {len(exe)}  {probe.EXE_NAME}\n{hashlib.sha256(manifest).hexdigest()}  {len(manifest)}  STAGE_MANIFEST.json\n", encoding="utf-8")
    return lst


def test_install_must_equal_the_audited_payload_and_says_so(monkeypatch, tmp_path):
    fake = Fake(monkeypatch, tmp_path)
    p = _probe(fake, tmp_path, payload_list=_payload_list(tmp_path))
    results = p.execute()
    i1 = next(r for r in results if r["case"] == "I1-install")
    assert i1["verdict"] == "PASS" and "2 audited payload files are byte-identical" in i1["reason"]
    assert _verdicts(results)["R1-reinstall"] == "PASS"  # the reinstall is held to the same list


@pytest.mark.parametrize("what", ["changed", "missing", "extra"])
def test_a_differing_install_is_a_fail_with_the_file_named(monkeypatch, tmp_path, what):
    fake = Fake(monkeypatch, tmp_path)
    lst = _payload_list(tmp_path, exe=b"different" if what == "changed" else b"exe")
    if what == "missing":
        lst.write_text(lst.read_text(encoding="utf-8") + "00" * 32 + "  1  data/gone.json\n", encoding="utf-8")
    if what == "extra":
        lst.write_text(lst.read_text(encoding="utf-8").splitlines()[0] + "\n", encoding="utf-8")  # the manifest is installed but not in the list
    p = _probe(fake, tmp_path, payload_list=lst)
    results = p.execute()
    i1 = next(r for r in results if r["case"] == "I1-install")
    assert i1["verdict"] == "FAIL" and {"changed": "changed: " + probe.EXE_NAME, "missing": "missing in install: data/gone.json", "extra": "not in the audited payload: STAGE_MANIFEST.json"}[what] in i1["reason"]
    assert _verdicts(results)["S1-start-1-foreign-cwd"] == "NOT_RUN"


def test_numba_cache_files_beside_the_program_fail_the_start(monkeypatch, tmp_path):
    fake = Fake(monkeypatch, tmp_path, stray_cache=True)
    results = _probe(fake, tmp_path).execute()
    s1 = next(r for r in results if r["case"].startswith("S1"))
    assert s1["verdict"] == "FAIL" and "numba_cache/x.nbi" in s1["reason"]


def test_probe_isolates_the_per_user_cache_folder_and_does_not_set_numba_cache_dir(monkeypatch, tmp_path):
    fake = Fake(monkeypatch, tmp_path)
    p = _probe(fake, tmp_path)
    p.execute(short=True)
    assert all(Path(e["LOCALAPPDATA"]) == p.work / "local appdata" for e in fake.envs)
    assert all("NUMBA_CACHE_DIR" not in e for e in fake.envs)
    monkeypatch.setenv("NUMBA_CACHE_DIR", "/ci/job/cache")
    assert "NUMBA_CACHE_DIR" not in probe._clean_env({"A": "1"}) and probe._clean_env({"A": "1"})["A"] == "1"


def test_list_parsing_and_comparison_helpers():
    assert probe.parse_payload_list("aa  3  x/y z.txt\n\nbb  1  w\n") == {"x/y z.txt": "aa", "w": "bb"}
    assert probe.compare_installed_with_payload({"a": "1", "unins000.exe": "9", "unins000.dat": "8"}, {"a": "1"}) == []
    assert probe.compare_installed_with_payload({"a": "2", "sub/unins000.exe": "9"}, {"a": "1"}) == ["changed: a", "not in the audited payload: sub/unins000.exe"]


# ------------------------------------------------------------ r4: cold/warm across NEW processes, nothing written beside the program or into the cwd


def _cache(files, before, seconds, frozen=True):
    return {"frozen": frozen, "files_before": before, "files_after": len(files), "first_use_seconds": seconds,
            "files": [{"name": n, "bytes": b, "mtime_ns": m} for n, (b, m) in sorted(files.items())]}


FILES = {"game.core.x/x.f-1.py312.nbi": (100, 1_000), "game.core.x/x.f-1.py312.1.nbc": (5000, 2_000)}


def test_reuse_is_proved_only_by_identical_files_and_a_much_shorter_first_use():
    cold = _cache(FILES, 0, 48.0)
    assert probe.cache_reuse_problems(cold, _cache(FILES, 2, 1.1)) == []
    assert probe.cache_reuse_problems(cold, _cache(FILES, 2, 30.0)) and "did not help" in probe.cache_reuse_problems(cold, _cache(FILES, 2, 30.0))[0]
    rewritten = dict(FILES, **{"game.core.x/x.f-1.py312.1.nbc": (5000, 9_999)})
    assert any("rewritten" in p for p in probe.cache_reuse_problems(cold, _cache(rewritten, 2, 1.0)))
    extra = dict(FILES, **{"other/y.nbi": (1, 1)})
    assert any("new" in p for p in probe.cache_reuse_problems(cold, _cache(extra, 2, 1.0)))
    assert any("no cache files" in p for p in probe.cache_reuse_problems(_cache({}, 0, 1.0), _cache({}, 0, 1.0)))
    assert any("began with 0" in p for p in probe.cache_reuse_problems(cold, _cache(FILES, 0, 1.0)))
    assert probe.cache_reuse_problems(_cache(FILES, 0, 1.2), _cache(FILES, 2, 1.0)) == []  # a start that was never slow needs no speed-up


class ReportingExe:
    """A pretend packaged EXE that writes a canned self-test report (no real self-test), to drive the cold/warm comparison."""

    def __init__(self, caches, write_into_cwd=None):
        self.caches, self.write_into_cwd, self.n = caches, write_into_cwd, 0

    def run_exe(self, exe, cwd, env, timeout):
        c = self.caches[min(self.n, len(self.caches) - 1)]
        self.n += 1
        # acceptance R4: a canned passing report lists the checks a start must report (the probe refuses one without them)
        checks = [{"name": n, "ok": True, "detail": ""} for n in probe.required_checks(env["EARTHTOSPACE_SELFTEST"], env["EARTHTOSPACE_SELFTEST_LAYOUT"], bool(c.get("frozen")))]
        Path(env["EARTHTOSPACE_SELFTEST_OUT"]).write_text(json.dumps({"passed": True, "exit_code": 0, "checks": checks, "cache": c}), encoding="utf-8")
        if self.write_into_cwd:
            (Path(cwd) / "numba").mkdir(exist_ok=True)
            (Path(cwd) / "numba" / "k.nbi").write_bytes(b"i")
        return 0


def _portable(tmp_path, exe, **kw):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / probe.EXE_NAME).write_bytes(b"exe")
    p = probe.Probe(Path("none"), tmp_path / "work", lambda *a: 0, exe.run_exe, 5.0, keep_logs=tmp_path / "keep", packaged=False, **kw)
    return p, dist


def test_three_portable_starts_with_a_reused_cache_pass_and_say_so(tmp_path):
    exe = ReportingExe([_cache(FILES, 0, 48.0), _cache(FILES, 2, 1.1), _cache(FILES, 2, 0.9)])
    p, dist = _portable(tmp_path, exe)
    results = p.execute_portable(dist)
    assert [r["verdict"] for r in results] == ["PASS"] * 3
    assert "cold" in results[0]["reason"] and "48.0s" in results[0]["reason"]
    assert "reused by a new process" in results[1]["reason"] and "48.0s -> 1.1s" in results[1]["reason"]
    assert sorted(f.name for f in (tmp_path / "keep").iterdir()) == [f"selftest-separate-P{i}-start-{i}-{n}.json" for i, n in ((1, "foreign-cwd"), (2, "exe-dir-cwd"), (3, "odd-path-cwd"))]


def test_a_later_start_that_recompiled_is_a_fail(tmp_path):
    rewritten = dict(FILES, **{"game.core.x/x.f-1.py312.1.nbc": (5000, 7)})
    exe = ReportingExe([_cache(FILES, 0, 48.0), _cache(rewritten, 2, 47.0)])
    results = _portable(tmp_path, exe)[0].execute_portable(tmp_path / "dist")
    assert results[1]["verdict"] == "FAIL" and "not reused" in results[1]["reason"]


def test_cache_files_in_the_working_folder_are_a_fail_even_if_the_install_folder_is_clean(tmp_path):
    results = _portable(tmp_path, ReportingExe([_cache(FILES, 0, 5.0)], write_into_cwd=True))[0].execute_portable(tmp_path / "dist")
    assert results[0]["verdict"] == "FAIL" and "working folder" in results[0]["reason"] and "numba/k.nbi" in results[0]["reason"]


def test_a_source_run_report_is_not_compared(tmp_path):
    exe = ReportingExe([_cache(FILES, 0, 48.0, frozen=False), _cache({}, 0, 90.0, frozen=False)])
    assert [r["verdict"] for r in _portable(tmp_path, exe)[0].execute_portable(tmp_path / "dist")][:2] == ["PASS", "PASS"]


def test_overlap_inside_the_player_files_in_the_install_folder_are_not_payload_differences(monkeypatch, tmp_path):
    """CI (5dd6095): layout 'inside' keeps the player's folder inside the install folder, so after the first uninstall the reinstall
    sees saves and mods there; they are player data, not unaudited payload. Everything else is still compared."""
    fake = Fake(monkeypatch, tmp_path)
    p = _probe(fake, tmp_path, layout="inside", payload_list=_payload_list(tmp_path))
    results = p.execute(short=True)
    assert _verdicts(results) == {c: "PASS" for c in ("I1-install", "S1-start-1-foreign-cwd", "U1-uninstall", "R1-reinstall", "S4-start-4-after-reinstall")}
    assert (p.user_data / "saves" / "sentinel.sgs").is_file()
    (p.install_dir / "stray_extra.dll").write_bytes(b"x")  # an unaudited file next to the program is still caught
    diff = probe.compare_installed_with_payload(probe.tree_hashes(p.install_dir, exclude=p.user_data), p.payload)
    assert diff == ["not in the audited payload: stray_extra.dll"]


# ------------------------------------------------------------ r4: the reinstall may not touch ANY user file, even to replace it with another valid save


def _valid_other_save(ud: Path, rel="saves/start_1.sgs"):
    """Replace a file by a different but VALID save (the case the independent Windows check found): another real game state."""
    from game.core.engine import SimulationCore
    from game.core.persistence import save_simulation

    core = SimulationCore.load_scenario(str(ROOT / "data" / "m1_scenario.json"), seed=7)
    for _ in range(5):
        core.step_week()
    (ud / rel).unlink()
    save_simulation(core, ud / rel)


MUTATIONS = {
    "another-valid-save": (lambda ud: _valid_other_save(ud), "changed: saves/start_1.sgs"),
    "one-byte-flipped": (lambda ud: (ud / "saves" / "start_1.sgs").write_bytes(bytes([(ud / "saves" / "start_1.sgs").read_bytes()[0] ^ 1]) + (ud / "saves" / "start_1.sgs").read_bytes()[1:]), "changed: saves/start_1.sgs"),
    "file-missing": (lambda ud: (ud / "saves" / "start_1.sgs").unlink(), "deleted: saves/start_1.sgs"),
    "unexpected-file-added": (lambda ud: (ud / "saves" / "surprise.sgs").write_bytes(b"x"), "added: saves/surprise.sgs"),
    "settings-rewritten": (lambda ud: (ud / "settings.json").write_text('{"map_theme": "other"}', encoding="utf-8"), "changed: settings.json"),
    "mod-sentinel-changed": (lambda ud: (ud / "mods" / "dummy_mod" / "payload.bin").write_bytes(b"x"), "changed: mods/dummy_mod/payload.bin"),
}


@pytest.mark.parametrize("layout", ["separate", "inside", "contains"])
@pytest.mark.parametrize("mutation", sorted(MUTATIONS))
def test_a_reinstall_that_alters_the_user_data_in_any_way_fails_R1_before_S4_runs(monkeypatch, tmp_path, layout, mutation):
    fn, expect = MUTATIONS[mutation]
    fake = Fake(monkeypatch, tmp_path, at_reinstall=fn)
    results = _probe(fake, tmp_path, layout=layout).execute(short=(layout != "separate"))
    v = _verdicts(results)
    r1 = next(r for r in results if r["case"] == "R1-reinstall")
    assert v["U1-uninstall"] == "PASS" and r1["verdict"] == "FAIL" and expect in r1["reason"]
    assert v["S4-start-4-after-reinstall"] == "NOT_RUN"  # S4 never ran, so it could not have masked the change by writing its own files


@pytest.mark.parametrize("layout", ["separate", "inside", "contains"])
def test_a_clean_reinstall_reports_the_real_user_bytes_after_R1_and_after_S4(monkeypatch, tmp_path, layout):
    fake = Fake(monkeypatch, tmp_path)
    p = _probe(fake, tmp_path, layout=layout)
    results = p.execute(short=(layout != "separate"))
    assert all(r["verdict"] == "PASS" for r in results)
    r1 = next(r for r in results if r["case"] == "R1-reinstall")
    s4 = next(r for r in results if r["case"].startswith("S4"))
    assert r1["user_files"]["saves/start_1.sgs"] == (p.user_data / "saves" / "start_1.sgs").stat().st_size  # the actual bytes, not a count
    assert "identical to the state right after the uninstall" in r1["reason"]
    assert set(s4["user_files"]) - set(r1["user_files"]) == {"saves/start_4.sgs"}  # S4 adds only its own save
    assert all(s4["user_files"][k] == v for k, v in r1["user_files"].items())  # and every earlier file keeps its size
    assert f"all {len(r1['user_files'])} files that existed right after the uninstall are byte-identical now" in s4["reason"]


def test_a_start_after_the_reinstall_that_replaces_an_older_file_is_caught_against_the_uninstall_baseline(monkeypatch, tmp_path):
    fake = Fake(monkeypatch, tmp_path, tamper_start="4")  # the EXE 'passes' but wrecks sentinel.sgs, which existed right after the uninstall
    results = _probe(fake, tmp_path).execute()
    s4 = next(r for r in results if r["case"].startswith("S4"))
    assert s4["verdict"] == "FAIL" and "saves/sentinel.sgs" in s4["reason"]


def test_a_start_may_add_only_its_own_save(monkeypatch, tmp_path):
    class Extra(Fake):
        def run_exe(self, exe, cwd, env, timeout):
            code = super().run_exe(exe, cwd, env, timeout)
            if env[st.ENV_FLAG] == "2":
                (Path(self.user_data) / "saves" / "extra.sgs").write_bytes(b"x")
            return code

    results = _probe(Extra(monkeypatch, tmp_path), tmp_path).execute()
    s2 = next(r for r in results if r["case"].startswith("S2"))
    assert s2["verdict"] == "FAIL" and "saves/extra.sgs" in s2["reason"]


def test_exact_diff_reports_deleted_added_and_changed_with_sizes():
    a = {"x": ("h1", 10), "y": ("h2", 5), "z": ("h3", 7)}
    b = {"x": ("h1", 10), "y": ("hX", 9), "w": ("h4", 1)}
    assert probe.exact_diff(a, b) == ["deleted: z (7 bytes)", "changed: y (5 -> 9 bytes)", "added: w (1 bytes)"]
    assert probe.exact_diff({"k": ("a", 3)}, {"k": ("b", 3)}) == ["changed: k (3 -> 3 bytes, same size, different bytes)"]
    assert probe.exact_diff(a, dict(a)) == []
