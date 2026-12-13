"""Use Codex Audit.spawn with a real child, failing group and optional signal error."""
import json
import subprocess
from pathlib import Path
import runpy
import sys
import tempfile
import traceback
from unittest.mock import patch

def check(pkg, harness, out, fail):
    runner = pkg / 'scripts/codex_audit_fix_runner.py'
    jobs = []
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        # Preserve the original worker entry point and simulate just one failing group.
        wrap = Path(tmp) / 'one_group.py'
        wrap.write_text(f'''import runpy
Audit = runpy.run_path({str(harness)!r})['Audit']
Audit.contract = Audit.pointers = Audit.anchor = Audit.policy_cases = lambda self: None
def concurrency(self):
    import builtins
    root, _, _ = self.fixture('control')
    a = self.spawn('reap-control', 'locked', self.args('recover', root))
    builtins.audit_jobs.append(a)
    self.await_stage(a, 'locked')
    raise PermissionError('injected group abort')
Audit.concurrency = concurrency
''', encoding='utf-8')
        args = [str(runner), '--pkg', str(pkg), '--scratch', tmp, '--output', str(out), '--harness', str(wrap)]
        if fail == 'observe':
            args.append('--no-reap')
        touch = Path.touch

        def signal(path, *a, **kw):
            if fail is True and path.name.endswith('.events.release'):
                raise PermissionError('injected signal denial')
            return touch(path, *a, **kw)

        error = "runner did not propagate ERROR"
        try:
            with patch('builtins.audit_jobs', jobs, create=True), patch.object(sys, 'argv', args), \
                    patch.object(Path, 'touch', signal):
                runpy.run_path(str(runner), run_name='__main__')
        except SystemExit as exc:
            error = None if exc.code == 1 else f"unexpected runner exit {exc.code}"
        except Exception:
            error = traceback.format_exc()
        finally:
            left = [p.pid for p, _, _ in jobs if p.poll() is None]
            for p, log, cmd in jobs:
                if p.pid in left:
                    Path(str(log) + '.release').touch()
                    try:
                        p.communicate(timeout=15)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.communicate()
                (out / 'events.log').write_bytes(log.read_bytes())
        notes = out / 'RUN_NOTES.json'
        n = json.loads(notes.read_bytes()) if notes.exists() else {}
        reaped = n.get('reaped_workers', [])
        ok = (not error and not left and len(jobs) == len(reaped) == 1 and
              n['workers_running_at_end'] == 0 and n['counts'] == {'ERROR': 1} and
              reaped[0]['pid'] == jobs[0][0].pid and reaped[0]['exit'] == jobs[0][0].returncode and
              (('signal_error' in reaped[0] and reaped[0]['exit'] != 0) if fail else reaped[0]['exit'] == 0))
        if fail == 'observe':
            ok = (not error and len(left) == 1 and not reaped and n['workers_running_at_end'] == 1
                  and n['counts'] == {'ERROR': 1})
        r = dict(mode=fail, runner_exception=error, left_alive=left,
                 after_cleanup=[p.poll() for p, _, _ in jobs], result='PASS' if ok else 'FAIL')
        (out / 'probe.json').write_text(json.dumps(r, indent=2) + '\n', encoding='utf-8')
        print(r)
        return ok

if __name__ == '__main__':
    package, original, evidence = map(lambda v: Path(v).resolve(), sys.argv[1:])
    sys.exit(not all([check(package, original, evidence / str(flag), flag) for flag in [False, True, 'observe']]))
