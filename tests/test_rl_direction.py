import importlib.util, os, sys, tempfile, unittest
os.environ["TE_HOME"] = tempfile.mkdtemp(prefix="te-rl-")
sys.path.insert(0, os.path.dirname(__file__))
spec = importlib.util.spec_from_file_location("rl", os.path.join(os.path.dirname(__file__), "..", "scripts", "rl-direction.py"))
rl = importlib.util.module_from_spec(spec); spec.loader.exec_module(rl)
import numpy as np

class SetupCode(unittest.TestCase):
    def bars(self, closes, opens):
        c, o = np.array(closes, float), np.array(opens, float)
        return o, c, np.maximum(o, c) + .001, np.minimum(o, c) - .001

    def test_retest_rejection_and_mirror(self):
        o, c, h, l = self.bars([100.1, 100.3, 100.2, 100.3] + [100.4] * 8 + [100.5], [100] * 4 + [100.3] * 8 + [100.3])
        l[3] = 100.0   # bar 3 taps the level 100.0 and closes above with a bullish body
        self.assertEqual(rl.setup_code(1, o, c, h, l, 100.0, 0.1, 12), 1)
        self.assertEqual(rl.setup_code(-1, -o + 200, -c + 200, -l + 200, -h + 200, 100.0, 0.1, 12), 1)

    def test_displacement(self):
        o = np.full(12, 100.0); c = np.r_[np.full(9, 100.0), 100.1, 100.2, 100.3]; o[9:] = [100.0, 100.1, 100.2]
        self.assertEqual(rl.setup_code(1, o, c, c + .001, o - .001, 100.05, 0.1, 12), 2)

    def test_none_and_slippage(self):
        z = np.full(12, 100.0)
        self.assertEqual(rl.setup_code(1, z, z, z, z, 100.0, 0.1, 12), 0)
        flat = np.full(5, 100.0)   # buy, nothing moves: loses spread + 2 slips
        r = rl.simulate(1, flat, flat, flat, flat, 0.1, 0.03)
        self.assertAlmostEqual(r, -(rl.SPREAD + 2 * rl.SLIP) / 0.1, places=6)
if __name__ == "__main__": unittest.main()
