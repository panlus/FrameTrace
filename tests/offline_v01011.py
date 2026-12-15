"""Offline QA also prohibits every real native open call."""
import sys
import unittest
from tests.offline_v01010 import guard as previous_guard


def guard(event, args):
    previous_guard(event, args)
    if event.startswith('os.startfile'):
        raise AssertionError('Real native open prohibited during QA')


if __name__ == '__main__':
    sys.addaudithook(guard)
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.discover('tests'))
    sys.exit(not result.wasSuccessful())
