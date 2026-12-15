"""Run existing tests with network/native-open and production-data guards."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))
from tests.offline_v01011 import guard as existing_guard
production = (Path.cwd() / 'data').resolve()

def guard(event, args):
    existing_guard(event, args)
    if event in ('open', 'os.listdir', 'os.scandir') and args and isinstance(args[0], (str, bytes)):
        path = Path(args[0].decode() if isinstance(args[0], bytes) else args[0]).resolve()
        if path == production or path.is_relative_to(production):
            raise AssertionError('Production data access prohibited')

if __name__ == '__main__':
    sys.addaudithook(guard)
    result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.discover('tests'))
    sys.exit(not result.wasSuccessful())
