import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout

from _load import load

floor = load("scripts", "cost_floor")


class CostFloor(unittest.TestCase):
    def test_stop_width_not_max_loss_decides(self):
        model = floor.model_with_slippage(0)
        small = floor.floor_for(400.0, 50000, 50, model, 0.10)
        big = floor.floor_for(400.0, 50000, 500, model, 0.10)
        self.assertEqual(small["stop_pct"], 1.10)
        self.assertEqual(big["stop_pct"], 1.10)

    def test_slippage_widens_the_floor(self):
        f5 = floor.floor_for(400.0, 50000, 500, floor.model_with_slippage(5), 0.10)
        f10 = floor.floor_for(400.0, 50000, 500, floor.model_with_slippage(10), 0.10)
        self.assertEqual((f5["stop_pct"], f10["stop_pct"]), (2.05, 3.05))

    def test_sizing_respects_capital(self):
        self.assertEqual(floor.size(400.0, 0.1, 50000, 500), 125)   # 1,250 by risk, 125 by cash

    def test_eternal_example_matches_the_scan(self):
        # 16 Dec ETERNAL: entry 413.30, stop 410.35 (0.71%): the scan reported a 14.9% cost share
        qty, cost, risk, share = floor.cost_share(413.30, (413.30 - 410.35) / 413.30 * 100, 50000, 50,
                                                  floor.model_with_slippage(0))
        self.assertAlmostEqual(share, 0.149, delta=0.01)

    def test_report_only_writes_nothing(self):
        d = tempfile.mkdtemp()
        cwd = os.getcwd()
        try:
            os.chdir(d)
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(floor.main(["--capital", "50000", "--max-loss", "500"]), 0)
            self.assertEqual(os.listdir(d), [])
            self.assertIn("Report only", out.getvalue())
        finally:
            os.chdir(cwd)
            os.rmdir(d)


if __name__ == "__main__":
    unittest.main()
