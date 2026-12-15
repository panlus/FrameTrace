"""Fail closed on real downloader, browser-private reads, external sockets or production DB."""
import sys
import unittest
from pathlib import Path
from tests.offline_v0106 import guard as base_guard

def guard(event,args):
    base_guard(event,args)
    if event == 'subprocess.Popen' and any('cookies-from-browser' in str(arg) for arg in args):
        raise AssertionError('Real browser-authorized subprocess prohibited')
    if event in ('open','os.listdir','os.scandir') and args and isinstance(args[0],(str,bytes)):
        path=str(args[0]).replace('\\','/').lower()
        if any(part in path for part in ('/google/chrome/','/microsoft/edge/','/mozilla/firefox/','/users/x/profile')):
            raise AssertionError('Browser private path access prohibited')

if __name__ == '__main__':
    sys.addaudithook(guard)
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.discover('tests'))
    sys.exit(not result.wasSuccessful())
