"""Audit guard for offline QA; loopback sockets are the only real network allowed."""
import ipaddress
from pathlib import Path
import sys
import unittest

def guard(event, args):
    if event in ('socket.connect', 'socket.getaddrinfo'):
        host = args[1][0] if event == 'socket.connect' else args[0]
        try: allowed = ipaddress.ip_address(host).is_loopback
        except ValueError: allowed = host == 'localhost'
        if not allowed: raise AssertionError('Offline QA blocked external network: ' + str(host))
    if event == 'subprocess.Popen' and 'yt-dlp' in str(args[0]).lower():
        raise AssertionError('Offline QA blocked actual yt-dlp execution')
    if event == 'sqlite3.connect':
        path = Path(args[0]).resolve()
        if path.is_relative_to(Path('data').resolve()):
            raise AssertionError('Production DB prohibited during QA')

if __name__ == '__main__':
    sys.addaudithook(guard)
    suite = unittest.defaultTestLoader.discover('tests')
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(not result.wasSuccessful())
