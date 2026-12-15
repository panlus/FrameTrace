"""Execute dependency-free frontend link/DOM contracts alongside Python QA."""
import shutil
import subprocess
import unittest
from pathlib import Path


class ReportNavigationTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is required for frontend contract QA")
    def test_report_and_card_navigation_contracts(self):
        root = Path(__file__).resolve().parents[1]
        result = subprocess.run(["node", "--test", "tests/frontend_v04.mjs"], cwd=root,
                                capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
