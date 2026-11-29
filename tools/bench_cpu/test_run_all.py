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


class Process:
    def __init__(self, pid, children=()):
        self.pid, self.below, self.killed = pid, list(children), False

    def children(self, recursive=False):
        return self.below

    def kill(self):
        self.killed = True


class Timeout(unittest.TestCase):
    def test_an_unrelated_runner_survives(self):
        runner, other = Process(2), Process(9)      # other: a runner started by someone else, from the same folder
        bench = Process(1, [runner])
        table = {p.pid: p for p in (bench, runner, other)}
        psutil = mock.Mock(NoSuchProcess=Gone, Process=table.__getitem__,
                           process_iter=mock.Mock(return_value=list(table.values())))
        child = mock.Mock(pid=1)
        child.wait.side_effect = [subprocess.TimeoutExpired('bench', 1), 0]
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(sys.modules, psutil=psutil), \
                mock.patch.object(run_all.subprocess, 'Popen', return_value=child):
            self.assertEqual(run_all.run_one(['bench'], Path(d) / 'run.log', 1), 'timeout')
        self.assertEqual((bench.killed, runner.killed, other.killed), (True, True, False))


if __name__ == '__main__':
    unittest.main()
