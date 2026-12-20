"""P3 工作流并发 start/resume 独占锁回归测试。"""
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from _support import ROOT
from vip.v3.store import Store
from vip.v3 import workflow, adversarial
from test_p3_02_report_review import populate, request


def _readline_with_timeout(stream, timeout=10):
    """Read one line in a helper thread so a hung child cannot block the test forever."""
    out = []

    def reader():
        try:
            out.append(stream.readline())
        except Exception as exc:  # pragma: no cover - surfaces as test failure
            out.append(exc)

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise AssertionError(f'timed out after {timeout}s waiting for subprocess output')
    if not out:
        return ''
    if isinstance(out[0], Exception):
        raise out[0]
    return out[0]


class WorkflowConcurrencyTests(unittest.TestCase):
    def test_exclusive_lock_rejects_concurrent_start_resume_review_and_releases_on_error(self):
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                populate(db)
                first = workflow.start(db, request('conc-first', research_mode='ordinary'))
                self.assertEqual(first['status'], 'COMPLETED')
                wid = first['workflow_id']
                with workflow.exclusive(db, 'test holder'):
                    with self.assertRaisesRegex(workflow.WorkflowBusyError, 'in progress'):
                        workflow.start(db, request('conc-first', research_mode='ordinary'))
                    with self.assertRaisesRegex(workflow.WorkflowBusyError, 'in progress'):
                        workflow.resume(db, wid)
                    with self.assertRaisesRegex(workflow.WorkflowBusyError, 'in progress'):
                        workflow.update_request(db, wid, {'research_mode': 'deep_research'})
                    with self.assertRaisesRegex(workflow.WorkflowBusyError, 'in progress'):
                        workflow.submit_assumptions(db, wid, case=request()['case'])
                    with self.assertRaisesRegex(workflow.WorkflowBusyError, 'in progress'):
                        adversarial.submit_review(db, wid, {})
                    with self.assertRaisesRegex(workflow.WorkflowBusyError, 'in progress'):
                        adversarial.submit_response(db, wid, 'missing', {})
                # After lock release, replay/read/mutation work, and lock file persistence is harmless.
                replay = workflow.start(db, request('conc-first', research_mode='ordinary'))
                self.assertTrue(replay.get('idempotent_replay'))
                self.assertEqual(workflow.resume(db, wid)['status'], 'COMPLETED')
                second = workflow.start(db, request('conc-second', research_mode='ordinary'))
                self.assertEqual(second['status'], 'COMPLETED')
                # Exception inside lock always releases both in-process and OS lock.
                with self.assertRaisesRegex(RuntimeError, 'boom'):
                    with workflow.exclusive(db, 'failing'):
                        raise RuntimeError('boom')
                # Validation errors inside a locked entrypoint also release the lock.
                with self.assertRaises(ValueError):
                    workflow.start(db, {'idempotency_key': 'bad'})
                third = workflow.start(db, request('conc-third', research_mode='ordinary'))
                self.assertEqual(third['status'], 'COMPLETED')
                self.assertTrue((Path(td) / 'db.sqlite.workflow.lock').exists())

    def test_concurrent_threaded_resume_and_start_rejected_then_success_after_finish(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / 'db.sqlite'
            with Store(db_path) as db:
                populate(db)
                first = workflow.start(db, request('thread-first', research_mode='ordinary'))
                wid = first['workflow_id']
                self.assertEqual(first['status'], 'COMPLETED')
                entered = threading.Event()
                release = threading.Event()
                orig_advance = workflow._advance

                def slow_advance(*args, **kwargs):
                    entered.set()
                    if not release.wait(10):
                        raise RuntimeError('test timeout waiting to release slow advance')
                    return orig_advance(*args, **kwargs)

                results, errors = [], []

                def writer():
                    try:
                        with Store(db_path) as db2:
                            results.append(workflow.resume(db2, wid))
                    except Exception as exc:
                        errors.append(exc)

                with mock.patch.object(workflow, '_advance', side_effect=slow_advance):
                    t = threading.Thread(target=writer)
                    try:
                        t.start()
                        self.assertTrue(entered.wait(5), 'writer did not enter resume under lock')
                        with self.assertRaisesRegex(workflow.WorkflowBusyError, 'in progress'):
                            workflow.resume(db, wid)
                        with self.assertRaisesRegex(workflow.WorkflowBusyError, 'in progress'):
                            workflow.start(db, request('thread-new', research_mode='ordinary'))
                    finally:
                        release.set()
                        if t.is_alive():
                            t.join(15)
                    self.assertFalse(t.is_alive())
                self.assertEqual(errors, [])
                self.assertEqual(results[0]['status'], 'COMPLETED')
                self.assertEqual(workflow.start(db, request('thread-new', research_mode='ordinary'))['status'], 'COMPLETED')

    def test_relative_store_path_and_absolute_path_share_lock_after_cwd_change(self):
        with tempfile.TemporaryDirectory() as td:
            old_cwd = os.getcwd()
            db_path = Path(td) / 'db.sqlite'
            try:
                os.chdir(td)
                with Store('db.sqlite') as rel_db:
                    self.assertEqual(rel_db.path, db_path.resolve())
                    populate(rel_db)
                    with workflow.exclusive(rel_db, 'relative holder'):
                        os.chdir('/')
                        with Store(db_path) as abs_db:
                            with self.assertRaisesRegex(workflow.WorkflowBusyError, 'in progress'):
                                with workflow.exclusive(abs_db, 'absolute holder'):
                                    pass
                    with Store(db_path) as abs_db2:
                        with workflow.exclusive(abs_db2, 'absolute after release'):
                            pass
            finally:
                os.chdir(old_cwd)

    @unittest.skipUnless(workflow.fcntl is not None, 'POSIX O_RDONLY lock fallback')
    def test_stale_read_only_lock_file_does_not_block_writable_database(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / 'db.sqlite'
            with Store(db_path) as db:
                populate(db)
                lock_path = Path(str(db.path) + '.workflow.lock')
                lock_path.write_text('0', encoding='ascii')
                lock_path.chmod(0o444)
                try:
                    st = workflow.start(db, request('stale-ro', research_mode='ordinary'))
                    self.assertEqual(st['status'], 'COMPLETED')
                finally:
                    lock_path.chmod(0o600)

    def test_missing_os_lock_backend_fails_closed_and_releases_in_process_guard(self):
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                populate(db)
                with mock.patch.object(workflow, 'fcntl', None), \
                        mock.patch.object(workflow, 'msvcrt', None):
                    with self.assertRaisesRegex(workflow.WorkflowLockError, 'locking backend'):
                        with workflow.exclusive(db, 'backend'):
                            pass
                self.assertEqual(workflow.start(db, request('backend-after', research_mode='ordinary'))['status'],
                                 'COMPLETED')

    def test_concurrent_store_open_on_blank_database_initializes_once(self):
        with tempfile.TemporaryDirectory() as td:
            for trial in range(4):
                path = Path(td) / f'blank-{trial}.sqlite'
                barrier = threading.Barrier(2)
                results, errors = [], []

                def opener():
                    try:
                        barrier.wait(5)
                        with Store(path) as store:
                            results.append((store.schema_state, store.schema_version))
                    except Exception as exc:
                        errors.append(exc)

                threads = [threading.Thread(target=opener) for _ in range(2)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join(15)
                self.assertFalse(any(t.is_alive() for t in threads), 'store opener thread hung')
                self.assertEqual(errors, [], f'concurrent blank Store init failed: {errors}')
                self.assertEqual(sorted(results), [('current_v3', 3), ('current_v3', 3)])

    @unittest.skipUnless(workflow.fcntl is not None or workflow.msvcrt is not None, 'OS file lock unavailable')
    def test_cross_process_exclusive_lock_rejects_start_and_resume(self):
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / 'db.sqlite'
            with Store(db_path) as db:
                populate(db)
                existing = workflow.start(db, request('proc-first', research_mode='ordinary'))
                wid = existing['workflow_id']
                self.assertEqual(existing['status'], 'COMPLETED')
                env = dict(os.environ)
                env['PYTHONPATH'] = str(ROOT / 'src') + os.pathsep + env.get('PYTHONPATH', '')
                env['PYTHONDONTWRITEBYTECODE'] = '1'
                script = (
                    'import sys\n'
                    'from vip.v3.store import Store\n'
                    'from vip.v3 import workflow\n'
                    'with Store(sys.argv[1]) as db:\n'
                    '    with workflow.exclusive(db, "cross-process holder"):\n'
                    '        print("LOCKED", flush=True)\n'
                    '        sys.stdin.readline()\n'
                )
                child = subprocess.Popen([sys.executable, '-c', script, str(db_path)],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, text=True, env=env)
                try:
                    try:
                        line = _readline_with_timeout(child.stdout, timeout=10).strip()
                    except AssertionError as exc:
                        raise AssertionError(str(exc)) from None
                    self.assertEqual(line, 'LOCKED')
                    with self.assertRaisesRegex(workflow.WorkflowBusyError, 'in progress'):
                        workflow.start(db, request('proc-new', research_mode='ordinary'))
                    with self.assertRaisesRegex(workflow.WorkflowBusyError, 'in progress'):
                        workflow.resume(db, wid)
                    with self.assertRaisesRegex(workflow.WorkflowBusyError, 'in progress'):
                        adversarial.submit_review(db, wid, {})
                    child.stdin.write('release\n')
                    child.stdin.flush()
                    child.stdin.close()
                    self.assertEqual(child.wait(timeout=10), 0)
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait(timeout=5)
                    for pipe in (child.stdin, child.stdout, child.stderr):
                        if pipe is not None and not pipe.closed:
                            pipe.close()
                self.assertEqual(workflow.resume(db, wid)['status'], 'COMPLETED')
                self.assertEqual(workflow.start(db, request('proc-new', research_mode='ordinary'))['status'], 'COMPLETED')


if __name__ == '__main__':
    unittest.main()
