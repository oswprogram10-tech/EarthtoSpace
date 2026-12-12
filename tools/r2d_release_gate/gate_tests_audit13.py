"""Run with python -IB gate_tests_audit13.py PKG (gate and policy from the package under test)."""
import contextlib
import io
import os
from pathlib import Path
import runpy
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid


LABEL = 'F-111-R1-G2'
RUN = 'abc123456789'


class Audit13(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.staging = self.root / '.staging'
        self.failed = self.root / '.failed'
        self.diag = self.root / 'diagnostics'
        for p in (self.staging, self.failed, self.diag, self.root / 'releases', self.root / '.quarantine'):
            p.mkdir()
        self.job = self.staging / (LABEL + '.' + RUN)
        self.dest = self.failed / self.job.name
        self.abandoned = self.failed / (self.job.name + '.abandoned')
        self.marker = self.job / 'FAILED.txt'
        self.g = runpy.run_path(str(PKG / 'scripts/release_gate_v2.py'))['main'].__globals__

    def invoke(self, expected, label=None):
        cmd = ['gate', 'recover' if label is None else 'build', '--root', str(self.root),
               '--policy', str(PKG / 'RELEASE_POLICY.json')]
        if label is not None:
            cmd.extend(['--label', label, '--inputs', str(PKG / 'inputs'), '--baselines', str(PKG / 'baselines'),
                        '--compiler', str(PKG / 'compiler/d_ref_compiler_claude.py')])
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, 'argv', cmd), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.g['main']()
        self.assertNotIn('Traceback', err.getvalue())
        self.assertEqual(code, expected, out.getvalue())
        return out.getvalue()

    def dead_run(self):
        self.job.mkdir()
        (self.job / 'data').write_bytes(b'keep')

    def test_partial_marker(self):
        self.dead_run()
        real_open = open

        @contextlib.contextmanager
        def writer(*a, **kw):
            with real_open(*a, **kw) as stream:
                yield stream
                raise OSError('flush failed')

        def fail_marker(path, *a, **kw):
            return (writer if Path(path) == self.marker else real_open)(path, *a, **kw)

        with patch('builtins.open', fail_marker):
            self.invoke(6)
        self.assertFalse(self.marker.exists())
        self.assertEqual((self.job / 'data').read_bytes(), b'keep')
        self.invoke(0)
        self.invoke(0)
        self.assertEqual((self.abandoned / 'data').read_bytes(), b'keep')
        self.assertEqual(list(self.failed.iterdir()), [self.abandoned])

    def test_exclusive_open_lost(self):
        self.dead_run()
        real_open = open

        def race(path, *a, **kw):
            if Path(path) == self.marker:
                self.marker.write_bytes(b'other writer')
            return real_open(path, *a, **kw)

        with patch('builtins.open', race):
            self.invoke(6)
        self.assertEqual(self.marker.read_bytes(), b'other writer')

    def test_rollback_report(self):
        self.dead_run()
        with patch.object(os, 'rename', side_effect=PermissionError), patch.object(os, 'unlink', side_effect=PermissionError):
            msg = self.invoke(6)
        self.assertIn('cleanup failed', msg)
        self.assertNotIn('staging of every label unchanged', msg)
        self.assertTrue(self.marker.exists())
        self.invoke(6)

    def test_root_problem_survives_fault(self):
        self.dead_run()
        real_list = os.listdir

        def deny_root(path):
            if Path(path) == self.root:
                raise PermissionError
            return real_list(path)

        with patch.object(os, 'listdir', deny_root), patch.object(os, 'rename', side_effect=PermissionError):
            msg = self.invoke(6)
        self.assertIn('cannot enumerate ROOT', msg)
        self.assertIn('cannot move', msg)
        self.assertFalse(self.marker.exists())

    def test_staging_only_check(self):
        self.dead_run()
        (self.diag / LABEL).touch()
        original = self.g['staging_only_stops']

        def check(*a, **kw):
            with patch.object(os, 'listdir', side_effect=PermissionError):
                return original(*a, **kw)

        with patch.dict(self.g, staging_only_stops=check):
            self.invoke(7)
        self.assertTrue(self.job.is_dir())

    def test_late_io(self):
        self.dead_run()
        original = self.g['move_abandoned_staging']
        for op, target in [('lstat', self.job), ('listdir', self.staging)]:
            real = getattr(os, op)

            def deny(path, *a, **kw):
                if Path(path) == target:
                    raise PermissionError
                return real(path, *a, **kw)

            def move(*a, **kw):
                with patch.object(os, op, deny):
                    return original(*a, **kw)

            with self.subTest(op=op), patch.dict(self.g, move_abandoned_staging=move):
                self.invoke(6)
                self.assertTrue(self.job.is_dir())

    def test_rejected_alias_after_wait(self):
        lock = self.g['RootLock']
        enter = lock.__enter__

        def acquire(instance):
            (self.diag / 'UNKNOWN').mkdir()
            return enter(instance)

        with patch.object(lock, '__enter__', acquire):
            self.assertIn('G-COLLISION', self.invoke(2, 'unknown'))
        self.assertEqual([p.name for p in self.diag.iterdir()], ['UNKNOWN'])

    def failed_build(self):
        with patch.dict(os.environ, D_GATE_TEST_MODE='1', D_GATE_TEST_FAULT='staging', D_GATE_TEST_FAULT_MODE='raise'), \
                patch.object(uuid, 'uuid4', return_value=uuid.UUID(RUN + '0' * 20)):
            self.assertIn('BUILD RESULT', self.invoke(6, LABEL))
        self.assertTrue(self.job.is_dir())

    def test_unowned_job(self):
        self.dead_run()
        self.marker.write_bytes(b'old')
        self.failed_build()
        self.assertEqual(self.marker.read_bytes(), b'old')
        self.assertFalse(self.dest.exists())

    def test_old_destination(self):
        self.dest.mkdir()
        marker = self.dest / 'FAILED.txt'
        marker.write_bytes(b'old')
        self.failed_build()
        self.assertEqual(marker.read_bytes(), b'old')
        self.assertEqual(list(self.dest.iterdir()), [marker])

    def test_active_move_denied(self):
        with patch.object(os, 'rename', side_effect=PermissionError):
            self.failed_build()
        self.assertFalse(self.marker.exists())
        self.assertFalse(self.dest.exists())


if __name__ == '__main__':
    PKG = Path(sys.argv.pop(1)).resolve()
    unittest.main(verbosity=2)
