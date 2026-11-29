import unittest
from tools.run_probe import analyze, bounded
import argparse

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


if __name__ == '__main__':
    unittest.main()
