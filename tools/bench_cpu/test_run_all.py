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


class Gone(Exception):
    pass


class Error(Exception):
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


class Timeout(unittest.TestCase):
    def _run(self, bench, runner, other):
        table = {p.pid: p for p in (bench, runner, other)}
        child = mock.Mock(pid=bench.pid)
        child.wait.side_effect = [subprocess.TimeoutExpired('bench', 1), 0]
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(sys.modules, psutil=make_psutil(table)), \
                mock.patch.object(run_all.subprocess, 'Popen', return_value=child):
            return run_all.run_one(['bench'], Path(d) / 'run.log', 1), child

    def test_an_unrelated_runner_survives(self):
        runner, other = Process(2), Process(9)      # other: a runner started by someone else, from the same folder
        bench = Process(1, [runner])
        code, child = self._run(bench, runner, other)
        self.assertEqual(code, 'timeout')
        self.assertEqual((bench.killed, runner.killed, other.killed), (True, True, False))

    def test_cleanup_continues_when_one_child_refuses(self):
        runner, other = Refusing(2), Process(9)
        bench = Process(1, [runner])
        code, child = self._run(bench, runner, other)
        self.assertTrue(code.startswith('timeout; left:'), code)
        self.assertIn('2', code)
        self.assertTrue(bench.killed)               # the parent is still stopped and reaped
        self.assertFalse(runner.killed)
        self.assertFalse(other.killed)
        self.assertEqual(child.wait.call_count, 2)  # the parent was reaped after the tree was killed


if __name__ == '__main__':
    unittest.main()
