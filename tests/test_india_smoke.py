import os
import subprocess
import sys
import unittest

from _load import ROOT


class IndiaSmoke(unittest.TestCase):
    def test_offline_chain_creates_manual_ticket_without_sending_an_order(self):
        script = os.path.join(ROOT, "scripts", "smoke_india.py")
        result = subprocess.run(
            [sys.executable, script], cwd=ROOT, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("India smoke test passed (offline", result.stdout)
        self.assertIn("no order was sent", result.stdout)


if __name__ == "__main__":
    unittest.main()
