"""Run the unittest safety regressions through the isolated tier runner."""
import unittest

suite = unittest.defaultTestLoader.discover('tests', pattern='test_production_safety.py')
result = unittest.TextTestRunner(verbosity=2).run(suite)
print(f'{result.testsRun} checks, {len(result.failures) + len(result.errors)} failed')
raise SystemExit(not result.wasSuccessful())
