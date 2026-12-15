"""Offline localhost built-asset smoke and mocked authorization API acceptance."""
import sys
import unittest
from pathlib import Path
from tests.offline_v01011 import guard
from tests.helpers import ROOT, workspace_temp
from tests.smoke_v09 import serving, request
from tests.test_api import EntryAssetParser
from tests.test_v01010 import AuthorizationTests
from tests.test_v01011 import OpenDownloadTests

if __name__ == '__main__':
    sys.addaudithook(guard)
    with workspace_temp('smoke111-') as tmp:
        with serving(Path(tmp)) as owned:
            assert request(owned,'GET','/api/health')['version']=='1.1.4'
            assert owned.ui=='react'
            _,html=request(owned,'GET','/')
            assert html==(ROOT/'frontend/dist/index.html').read_bytes()
            parser=EntryAssetParser();parser.feed(html.decode())
            for path,mime in parser.assets:
                actual,body=request(owned,'GET','/'+path.lstrip('/'))
                assert mime in actual and body==(ROOT/'frontend/dist'/path.lstrip('/')).read_bytes()
    result=unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([AuthorizationTests('test_http_contract_safe_failure_preserves_success'), unittest.defaultTestLoader.loadTestsFromTestCase(OpenDownloadTests)]))
    if not result.wasSuccessful():sys.exit(1)
    print('PASS v1.1.4 isolated localhost assets, auth API, redaction, retained success; no real cookies or download')
