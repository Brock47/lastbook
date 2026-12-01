"""Timeout cleanup, when the runs stop, and the memory abort row. Processes and results are stand-ins; nothing is started.

  python -B -m unittest discover -s tools/bench_cpu
"""
import io
import json
import runpy
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_all      # noqa: E402


class Error(Exception):
    pass


class Gone(Error):
    pass


class Denied(Error):
    pass


class Process:
    def __init__(self, pid, children=()):
        self.pid, self.below, self.killed = pid, list(children), False

    def children(self, recursive=False):
        return self.below

    def kill(self):
        self.killed = True


class Refusing(Process):
    def kill(self):
        raise Denied('refuses to stop')


def make_psutil(table):
    return mock.Mock(NoSuchProcess=Gone, Error=Error, Process=table.__getitem__,
                     process_iter=mock.Mock(return_value=list(table.values())))


class Unlistable(Process):
    def children(self, recursive=False):
        raise Denied('cannot list')


class Timeout(unittest.TestCase):
    def _run(self, bench, runner, other):
        table = {p.pid: p for p in (bench, runner, other)}
        child = mock.Mock(pid=bench.pid)
        child.wait.side_effect = [subprocess.TimeoutExpired('bench', 1), 0]
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(sys.modules, psutil=make_psutil(table)), \
                mock.patch.object(run_all.subprocess, 'Popen', return_value=child):
            return run_all.run_one(['bench'], Path(d) / 'run.log', 1), child

    def assert_benchmark_stopped(self, child):
        child.kill.assert_called_once_with()
        self.assertEqual(child.wait.call_count, 2)      # the timed-out wait, then the one after the kill

    def test_an_unrelated_runner_survives(self):
        runner, other = Process(2), Process(9)      # other: a runner started by someone else, from the same folder
        (code, left), child = self._run(Process(1, [runner]), runner, other)
        self.assertEqual((code, left), ('timeout', []))
        self.assertEqual((runner.killed, other.killed), (True, False))
        self.assert_benchmark_stopped(child)

    def test_cleanup_continues_when_one_child_refuses(self):
        runner, other = Refusing(2), Process(9)
        (code, left), child = self._run(Process(1, [runner]), runner, other)
        self.assertEqual((code, left), ('timeout', ['2: refuses to stop']))
        self.assertFalse(other.killed)
        self.assert_benchmark_stopped(child)

    def test_the_benchmark_is_stopped_when_its_children_cannot_be_listed(self):
        runner, other = Process(2), Process(9)
        (code, left), child = self._run(Unlistable(1), runner, other)
        self.assertEqual(code, 'timeout')
        self.assertEqual(left, ['1: could not list what it started: cannot list'])
        self.assertFalse(other.killed)
        self.assert_benchmark_stopped(child)


class Matrix(unittest.TestCase):
    def _main(self, outcome):
        """(exit code of main, or None when it finished; how many runs started) when every run ends with outcome."""
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(sys, 'argv', ['run_all.py', '--checkout', d, '--data', d]), \
                mock.patch.object(run_all, 'HERE', Path(d)), \
                mock.patch.object(run_all.checkout, 'commit', return_value='abc'), \
                mock.patch.object(run_all.time, 'sleep'), \
                mock.patch('builtins.print'), \
                mock.patch.object(run_all, 'run_one', return_value=outcome) as run_one:
            try:
                run_all.main()
                stopped = None
            except SystemExit as e:
                stopped = e.code
        return stopped, run_one.call_count

    def test_no_further_run_starts_when_something_may_be_left_running(self):
        stopped, runs = self._main(('timeout', ['2: refuses to stop']))
        self.assertTrue(stopped)      # not a success exit
        self.assertEqual(runs, 1)

    def test_no_further_run_starts_after_a_failed_run(self):
        stopped, runs = self._main((2, []))
        self.assertTrue(stopped)
        self.assertEqual(runs, 1)

    def test_the_other_runs_go_on_after_a_good_run_or_a_clean_timeout(self):
        for code in (0, 'timeout'):
            with self.subTest(code=code):
                self.assertEqual(self._main((code, [])), (None, 4))

    def test_a_run_that_ends_badly_after_saying_finished_is_run_again(self):
        for outcome in ((1, []), ('timeout', []), ('timeout', ['2: refuses to stop'])):
            started = []

            def stand_in(command, out_log, timeout):
                out = Path(command[command.index('--out') + 1])
                started.append(out.name)
                if len(started) > 1 and out.name != started[0]:
                    return 0, []
                out.write_text(json.dumps({'checkout_commit': 'abc', 'turns': [1], 'finished': 'now'}), encoding='utf-8')
                return outcome if len(started) == 1 else (0, [])

            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as d, \
                    mock.patch.object(sys, 'argv', ['run_all.py', '--checkout', d, '--data', d]), \
                    mock.patch.object(run_all, 'HERE', Path(d)), \
                    mock.patch.object(run_all.checkout, 'commit', return_value='abc'), \
                    mock.patch.object(run_all.time, 'sleep'), \
                    mock.patch('builtins.print'), \
                    mock.patch.object(run_all, 'run_one', side_effect=stand_in):
                try:
                    run_all.main()
                except SystemExit:
                    pass
                kept = json.loads((Path(d) / 'results' / 'abc' / started[0]).read_text(encoding='utf-8'))
                self.assertEqual(kept, {'checkout_commit': 'abc', 'turns': [1], 'exit': outcome[0]})
                first, before = started[0], len(started)
                run_all.main()
                self.assertIn(first, started[before:])


class Summary(unittest.TestCase):
    def row(self, **extra):
        """The memory abort row summarize.py prints for one stand-in result."""
        turn = {'label': 'short', 'total_s': 1, 'rounds': [], 'runner_pid_before': None, 'runner_pid_after': None,
                'stop_to_end_s': None, 'runner_peak_rss_gb': 1, 'min_available_gb': 0.3}
        result = {'model': 'x-it.gguf', 'cap': 'full', 'limits': 'default', 'turns': [turn], 'memory_abort': True, **extra}
        with tempfile.TemporaryDirectory() as d:
            script = Path(d) / 'summarize.py'
            script.write_bytes((Path(__file__).resolve().parent / 'summarize.py').read_bytes())
            out = Path(d) / 'results' / 'abc' / 'x.json'
            out.parent.mkdir(parents=True)
            out.write_text(json.dumps(result), encoding='utf-8')
            printed = io.TextIOWrapper(io.BytesIO(), encoding='utf-8')
            with mock.patch.object(sys, 'stdout', printed):
                runpy.run_path(str(script))
            printed.seek(0)
            return next(line for line in printed.read().splitlines() if 'MEMORY ABORT' in line)

    def test_a_recorded_reason_is_kept(self):
        self.assertIn('runner killed, committed memory at 98% of the limit |',
                      self.row(memory_abort_reason='committed memory at 98% of the limit'))

    def test_an_older_result_without_one_names_no_measure(self):
        self.assertIn('runner killed, memory guard |', self.row())


if __name__ == '__main__':
    unittest.main()
