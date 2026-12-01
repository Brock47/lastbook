"""Process-tree cleanup, the run matrix's stop/skip rules, and how summarize.py shows a run
that did not finish. Processes and results are stand-ins; nothing is started.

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
import harness      # noqa: E402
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


class Unlistable(Process):
    def children(self, recursive=False):
        raise Denied('cannot list')


def make_psutil(table):
    def process(pid):
        if pid not in table:
            raise Gone(pid)
        return table[pid]
    return mock.Mock(NoSuchProcess=Gone, Error=Error, Process=process)


class Cleanup(unittest.TestCase):
    def test_an_already_exited_benchmark_needs_no_cleanup(self):
        child = mock.Mock(pid=1)
        with mock.patch.object(harness, 'psutil', make_psutil({9: Process(9)})):
            cleanup = harness.kill_tree(child)
        self.assertEqual(cleanup.issues, [])
        child.kill.assert_not_called()


class Timeout(unittest.TestCase):
    def _run(self, bench, runner, other):
        table = {p.pid: p for p in (bench, runner, other)}
        child = mock.Mock(pid=bench.pid)
        child.wait.side_effect = [subprocess.TimeoutExpired('bench', 1), 0]
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(harness, 'psutil', make_psutil(table)), \
                mock.patch.object(harness.subprocess, 'Popen', return_value=child):
            return harness.run_one(['bench'], Path(d) / 'run.log', 1), child

    def assert_benchmark_stopped(self, child):
        child.kill.assert_called_once_with()
        self.assertEqual(child.wait.call_count, 2)      # the timed-out wait, then the one after the kill

    def test_an_unrelated_runner_survives(self):
        runner, other = Process(2), Process(9)
        outcome, child = self._run(Process(1, [runner]), runner, other)
        self.assertTrue(outcome.timed_out)
        self.assertEqual(outcome.leftover.issues, [])
        self.assertEqual((runner.killed, other.killed), (True, False))
        self.assert_benchmark_stopped(child)

    def test_cleanup_continues_when_one_child_refuses(self):
        runner, other = Refusing(2), Process(9)
        outcome, child = self._run(Process(1, [runner]), runner, other)
        self.assertTrue(outcome.timed_out)
        self.assertEqual([str(i) for i in outcome.leftover.issues], ['2: refuses to stop'])
        self.assertFalse(other.killed)
        self.assert_benchmark_stopped(child)

    def test_the_benchmark_is_stopped_when_its_children_cannot_be_listed(self):
        runner, other = Process(2), Process(9)
        outcome, child = self._run(Unlistable(1), runner, other)
        self.assertTrue(outcome.timed_out)
        self.assertEqual([str(i) for i in outcome.leftover.issues], ['1: could not list what it started: cannot list'])
        self.assertFalse(other.killed)
        self.assert_benchmark_stopped(child)


class Matrix(unittest.TestCase):
    def _main(self, outcome):
        """(exit code of main, or None when it finished; how many runs started) when every run ends
        with the given outcome."""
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
        outcome = harness.Outcome(timed_out=True, leftover=harness.Cleanup([harness.Issue(2, 'refuses to stop')]))
        stopped, runs = self._main(outcome)
        self.assertTrue(stopped)
        self.assertEqual(runs, 1)

    def test_no_further_run_starts_after_a_failed_run(self):
        stopped, runs = self._main(harness.Outcome(exit_code=2))
        self.assertTrue(stopped)
        self.assertEqual(runs, 1)

    def test_the_other_runs_go_on_after_a_good_run_or_a_clean_timeout(self):
        for outcome in (harness.Outcome(exit_code=0), harness.Outcome(timed_out=True)):
            with self.subTest(outcome=outcome):
                self.assertEqual(self._main(outcome), (None, 4))

    def test_a_run_that_ends_badly_after_saying_finished_is_run_again(self):
        for outcome in (harness.Outcome(exit_code=1),
                        harness.Outcome(timed_out=True),
                        harness.Outcome(timed_out=True, leftover=harness.Cleanup([harness.Issue(2, 'refuses to stop')]))):
            started = []

            def stand_in(command, out_log, timeout):
                out = Path(command[command.index('--out') + 1])
                started.append(out.name)
                if len(started) > 1 and out.name != started[0]:
                    return harness.Outcome(exit_code=0)
                out.write_text(json.dumps({'checkout_commit': 'abc', 'turns': [1], 'finished': 'now'}), encoding='utf-8')
                return outcome if len(started) == 1 else harness.Outcome(exit_code=0)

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
                expected = {'checkout_commit': 'abc', 'turns': [1]}
                if outcome.timed_out:
                    expected['timeout'] = True
                else:
                    expected['exit'] = outcome.exit_code
                if outcome.leftover.issues:
                    expected['left'] = [str(i) for i in outcome.leftover.issues]
                self.assertEqual(kept, expected)
                first, before = started[0], len(started)
                run_all.main()
                self.assertIn(first, started[before:])


class Summary(unittest.TestCase):
    def _lines(self, **extra):
        turn = {'label': 'short', 'total_s': 1, 'rounds': [], 'runner_pid_before': None, 'runner_pid_after': None,
                'stop_to_end_s': None, 'runner_peak_rss_gb': 1, 'min_available_gb': 0.3}
        result = {'model': 'x-it.gguf', 'cap': 'full', 'limits': 'default', 'turns': [turn], **extra}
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
            return printed.read().splitlines()

    def test_a_recorded_reason_is_kept(self):
        self.assertTrue(any('runner killed, committed memory at 98% of the limit' in line
                            for line in self._lines(memory_abort=True, memory_abort_reason='committed memory at 98% of the limit')))

    def test_an_older_result_without_one_names_no_measure(self):
        self.assertTrue(any('runner killed, memory guard' in line for line in self._lines(memory_abort=True)))

    def test_a_failed_run_is_shown_with_its_measurements(self):
        lines = self._lines(exit=1)
        self.assertTrue(any('NOT FINISHED: exit 1' in line for line in lines))
        self.assertTrue(any('| short | 1 |' in line for line in lines))       # the turn row is kept

    def test_a_timeout_is_shown_with_what_was_left(self):
        lines = self._lines(timeout=True, left=['2: refuses to stop'])
        self.assertTrue(any('NOT FINISHED: timed out; left: 2: refuses to stop' in line for line in lines))
        self.assertTrue(any('| short | 1 |' in line for line in lines))

    def test_a_clean_older_result_has_no_unfinished_note(self):
        self.assertFalse(any('NOT FINISHED' in line for line in self._lines(finished='now')))


if __name__ == '__main__':
    unittest.main()
