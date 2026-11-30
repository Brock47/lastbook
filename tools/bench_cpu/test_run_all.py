"""A timed-out run stops its own processes only. psutil and the processes are stand-ins; nothing is started.

  python -B -m unittest discover -s tools/bench_cpu
"""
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
    def test_no_further_run_starts_when_something_may_be_left_running(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(sys, 'argv', ['run_all.py', '--checkout', d, '--data', d]), \
                mock.patch.object(run_all, 'HERE', Path(d)), \
                mock.patch.object(run_all.checkout, 'commit', return_value='abc'), \
                mock.patch.object(run_all.time, 'sleep'), \
                mock.patch('builtins.print'), \
                mock.patch.object(run_all, 'run_one', return_value=('timeout', ['2: refuses to stop'])) as run_one:
            with self.assertRaises(SystemExit) as stopped:
                run_all.main()
        self.assertTrue(stopped.exception.code)      # not a success exit
        run_one.assert_called_once()


if __name__ == '__main__':
    unittest.main()
