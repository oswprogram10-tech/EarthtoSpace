"""POSIX regression checks. python -IB gate_tests_audit11.py PKG NEW_EVIDENCE_DIR"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
from unittest.mock import patch

L = 'F-111-R1-G2'


def snap(root):
    data = {}

    def visit(p):
        s = p.lstat()
        value = None
        if stat.S_ISLNK(s.st_mode):
            value = os.readlink(p)
        elif stat.S_ISREG(s.st_mode):
            value = hashlib.sha256(p.read_bytes()).hexdigest()
        data[p.relative_to(root).as_posix()] = [stat.filemode(s.st_mode), s.st_dev, s.st_ino, value]
        if stat.S_ISDIR(s.st_mode):
            for q in sorted(p.iterdir()):
                visit(q)
    visit(root)
    return data


def test(pkg, out):
    out.mkdir(parents=True)
    gate = pkg / 'scripts/release_gate_v2.py'
    spec = importlib.util.spec_from_file_location('audit_gate', gate)
    g = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(g)
    results = {}

    def record(name, expected, ok, **details):
        verdict = 'PASS' if ok else 'FAIL'
        results[name] = verdict
        print(name, verdict, details.get('code', ''))
        (out / (name + '.json')).write_text(json.dumps(dict(expected=expected, result=verdict, **details),
                                                       indent=2) + '\n', encoding='utf-8')

    cases = ['hardlinks', 'separate-links', 'marker-link', 'marker-hardlink', 'old-file', 'old-dir',
             'alias-request', 'mixed-retry', 'lock-wait', 'no-releases']
    if os.geteuid() != 0:
        cases += ['hidden-recover', 'hidden-build', 'hidden-stage', 'hidden-releases',
                  'lock-denied', 'diagnostic-denied', 'lock-verify', 'lock-reject', 'lock-recover']
    for case in cases:
        with tempfile.TemporaryDirectory() as tmp:
            r = Path(tmp)
            sd, dd, rd = r / '.staging', r / 'diagnostics', r / 'releases'
            for folder in (sd, dd, rd, r / '.failed', r / '.quarantine'):
                folder.mkdir()
            lock = r / '.gate.lock'
            lock.touch()
            receipt = pkg / 'release/releases' / L
            label = L
            protected = None
            build = case in ('hidden-build', 'hidden-stage', 'hidden-releases', 'alias-request',
                             'lock-wait', 'lock-denied', 'diagnostic-denied')
            exp = 2 if build else 7
            word = 'G-COLLISION' if build else 'RECOVER HELD'
            job = sd / 'x.run'
            if case == 'hardlinks':
                (dd / 'x').touch()
                os.link(dd / 'x', dd / 'y')
                job.mkdir()
                (sd / 'y.run').mkdir()
            elif case == 'separate-links':
                for n in ('x', 'y'):
                    (dd / n).symlink_to(rd)
                exp, word = 0, 'RECOVER CHANGES: none'
            elif case.startswith('marker-'):
                job.mkdir()
                (r / 'sentinel').write_bytes(b'keep')
                marker = job / 'FAILED.txt'
                if case == 'marker-link':
                    marker.symlink_to(r / 'sentinel')
                else:
                    os.link(r / 'sentinel', marker)
                exp, word = 6, 'RECOVER'
            elif case.startswith('old-'):
                old = r / '.failed/x.run.abandoned'
                if case == 'old-dir':
                    job.mkdir()
                    old.mkdir()
                else:
                    job.write_bytes(b'new')
                    old.write_bytes(b'old')
                exp, word = 6, 'RECOVER'
            elif case == 'alias-request':
                label = L.lower()
                (rd / L).mkdir()
            elif case == 'mixed-retry':
                shutil.copytree(receipt, rd / L)
                (rd / L / 'CURRENT').write_bytes(b'invalid')
                (rd / 'x').mkdir()
                (sd / 'X.run').mkdir()
                job.mkdir()
            elif case.startswith('hidden-'):
                protected = {'hidden-stage': sd, 'hidden-releases': rd}.get(case, dd)
                (protected / (L.lower() + ('.run' if protected == sd else ''))).mkdir()
                if not build:
                    (sd / (L + '.run')).mkdir()
            elif case == 'no-releases':
                rd.rmdir()
                job.mkdir()
                exp, word = 0, 'staging removed'
            elif case.startswith('lock-') and case != 'lock-wait':
                protected = lock
                exp, word = 6, 'BUILD RESULT'
                if case == 'lock-verify':
                    word = 'VERIFY'
                if case == 'lock-recover':
                    word = 'RECOVER'
                if case == 'lock-reject':
                    build, label, exp = True, 'UNLISTED', 3
            elif case == 'diagnostic-denied':
                protected = dd / L
                protected.mkdir()
                exp, word = 6, 'DIAGNOSTIC_NOT_WRITTEN'
            cmd = [sys.executable, '-IB', str(gate), 'build' if build else 'recover',
                   '--root', str(r), '--policy', str(pkg / 'RELEASE_POLICY.json')]
            if case == 'lock-verify':
                cmd[3] = 'verify'
                cmd += ['--label', L]
            if build:
                cmd += ['--label', label, '--inputs', str(pkg / 'inputs'), '--baselines', str(pkg / 'baselines'),
                        '--compiler', str(pkg / 'compiler/d_ref_compiler_claude.py')]
            if case == 'diagnostic-denied':
                cmd.append('--diagnostic')
            for attempt in range(2 if case == 'mixed-retry' else 1):
                before = snap(r)
                mode = 0o111 if case.startswith('hidden-') else 0o444 if protected == lock else 0o500
                if protected:
                    original = stat.S_IMODE(protected.lstat().st_mode)
                    protected.chmod(mode)
                try:
                    if case == 'lock-wait':
                        # Inject the new spelling precisely between stage A and locked stage B.
                        import fcntl
                        with lock.open('rb') as fh:
                            fcntl.flock(fh, fcntl.LOCK_EX)
                            hook = ("import runpy,sys,pathlib;g=runpy.run_path(sys.argv[1]);sys.argv=sys.argv[1:];"
                                    "cls=g['RootLock'];fn=cls.__enter__;"
                                    "cls.__enter__=lambda s:(print('WAIT',flush=True),fn(s))[1];sys.exit(g['main']())")
                            cmd = cmd[:2] + ['-c', hook] + cmd[2:]
                            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                            assert p.stdout.readline().strip() == 'WAIT'
                            (sd / (L.lower() + '.run')).mkdir()
                            before = snap(r)
                        stdout, stderr = p.communicate(timeout=30)
                        code = p.returncode
                    else:
                        p = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
                        stdout, stderr, code = p.stdout, p.stderr, p.returncode
                finally:
                    if protected:
                        protected.chmod(original)
                after = snap(r)
                delta = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
                allowed = not delta
                if case == 'mixed-retry':
                    allowed = (delta == ([] if attempt else [f'releases/{L}/CURRENT']) and
                               (rd / L / 'CURRENT').read_bytes() == (receipt / 'CURRENT').read_bytes() and
                               'STATE_NOT_CONFIRMED' not in stdout and 'journal removed' not in stdout)
                if case == 'no-releases':
                    allowed = (after.get('.failed/x.run.abandoned') == before['.staging/x.run'] and
                               '.staging/x.run' not in after and 'RECOVER CHANGES x:' in stdout)
                ok = allowed and code == exp and word in stdout and 'Traceback' not in stderr
                record(case + ('-again' if attempt else ''), [exp, word, 'preserve except documented recovery'],
                       ok, cmd=cmd, code=code, stdout=stdout, stderr=stderr, before=before, after=after,
                       delta=delta, permission=[str(protected), oct(mode)] if protected else None)

    for name in ('no-inode', 'stat-denied'):
        with tempfile.TemporaryDirectory() as tmp:
            r = Path(tmp)
            target = r / 'diagnostics/x'
            target.mkdir(parents=True)
            before = snap(r)
            real = os.lstat

            def probe(p, *args, **kwargs):
                s = real(p, *args, **kwargs)
                if Path(p) == target:
                    if name == 'stat-denied':
                        raise PermissionError('injected')
                    return os.stat_result((s.st_mode, 0, *s[2:]))
                return s
            with patch.object(os, 'lstat', probe):
                groups, unknown = g.label_collisions(str(r))
            after = snap(r)
            record(name, 'hold x only', set(unknown) == {'x'} and not groups and before == after,
                   groups=groups, unknown=unknown, before=before, after=after)
    return int('FAIL' in results.values())


if __name__ == '__main__':
    if os.name != 'posix':
        sys.exit('NOT_RUN: POSIX only')
    sys.exit(test(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
