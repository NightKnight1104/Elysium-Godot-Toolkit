import argparse
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.run_probe import analyze, bounded, main

LOG = ('Successful request/get pairs: 24\nFailures: 0\n'
       'Cache-retention observations (NOT a leak count): 3\n')


class AnalyzeTests(unittest.TestCase):
    def test_completed(self):
        result = analyze(LOG, 0, 24)
        self.assertEqual(result['status'], 'completed')
        self.assertEqual(result['cache_observations'], 3)
        self.assertFalse(result['leak_warning'])

    def test_warning_is_observation(self):
        result = analyze(LOG + 'WARNING: ObjectDB instances leaked at exit\n', 0, 24)
        self.assertEqual(result['status'], 'completed_with_leak_warning')
        self.assertTrue(result['leak_warning'])

    def test_counted_warning_is_observation(self):
        for warning in ('1 ObjectDB instance was leaked at exit', '9 ObjectDB instances were leaked at exit'):
            with self.subTest(warning=warning):
                result = analyze(LOG + f'WARNING: {warning} (run with --verbose for details).\n', 0, 24)
                self.assertEqual(result['status'], 'completed_with_leak_warning')

    def test_warning_mention_is_not_an_observation(self):
        result = analyze(LOG + 'Note: ObjectDB instances leaked at exit is a warning to look for.\n', 0, 24)
        self.assertFalse(result['leak_warning'])

    def test_incomplete_count(self):
        self.assertEqual(analyze(LOG, 0, 25)['status'], 'inconclusive')

    def test_failed_request(self):
        self.assertEqual(analyze(LOG.replace('Failures: 0', 'Failures: 1'), 0, 24)['status'], 'inconclusive')

    def test_nonzero_exit(self):
        self.assertEqual(analyze(LOG, 1, 24)['status'], 'inconclusive')

    def test_timeout(self):
        self.assertEqual(analyze(LOG, None, 24, True)['status'], 'inconclusive')

    def test_missing_summary(self):
        self.assertEqual(analyze('', 0, 24)['status'], 'inconclusive')

    def test_duplicate_summary(self):
        self.assertEqual(analyze(LOG + LOG, 0, 24)['status'], 'inconclusive')

    def test_engine_error(self):
        self.assertEqual(analyze(LOG + 'SCRIPT ERROR: invalid call\n', 0, 24)['status'], 'inconclusive')

    def test_impossible_cache_count(self):
        self.assertEqual(analyze(LOG.replace('count): 3', 'count): 25'), 0, 24)['status'], 'inconclusive')

    def test_bounds(self):
        parse = bounded(1, 12)
        self.assertEqual(parse('12'), 12)
        with self.assertRaises(argparse.ArgumentTypeError):
            parse('13')


class RunnerTests(unittest.TestCase):
    def test_launch_failure_preserves_evidence(self):
        with (
            tempfile.TemporaryDirectory() as temp,
            patch('tools.run_probe.shutil.which', return_value='godot'),
            patch('tools.run_probe.subprocess.run', side_effect=OSError(8, 'Exec format error')),
        ):
            output = Path(temp) / 'evidence'
            self.assertEqual(main(['--output', str(output)]), 1)
            self.assertIn('Could not start Godot: Exec format error', (output / 'import.log').read_text())
            summary = json.loads((output / 'summary.json').read_text())
            self.assertIsNone(summary['import']['exit_code'])
            self.assertFalse(summary['import']['timed_out'])
            self.assertEqual(summary['runs'], [])


if __name__ == '__main__':
    unittest.main()
