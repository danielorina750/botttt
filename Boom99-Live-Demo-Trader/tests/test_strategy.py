import unittest
from strategy import Strategy, next_stake


class StrategyTests(unittest.TestCase):
    def test_stakes(self):
        self.assertEqual(next_stake(-4), 6)
        self.assertEqual(next_stake(-6), 6)
        self.assertEqual(next_stake(0), 6)
        self.assertEqual(next_stake(3), 4)

    def test_pump_cooldown_reversal(self):
        x = Strategy(cooldown_seconds=30, pump_ticks=3, reversal_ticks=3)
        for i in range(21):
            x.tick(101-i, now=float(i))
        self.assertEqual(x.tick(81, now=21), 'idle')
        x.tick(82, now=22)
        x.tick(83, now=23)
        self.assertEqual(x.tick(84, now=24), 'pump')
        for i in range(25, 55):
            x.tick(84, now=i)
        self.assertEqual(x.tick(83, now=55), 'wait')
        self.assertEqual(x.tick(82, now=56), 'wait')
        self.assertEqual(x.tick(81, now=57), 'signal')

    def test_no_signal_during_cooldown(self):
        x = Strategy(cooldown_seconds=30)
        for i in range(21):
            x.tick(100-i, now=i)
        for i in range(3):
            r = x.tick(81+i, now=22+i)
        self.assertEqual(r, 'pump')
        for i in range(4):
            self.assertEqual(x.tick(80-i, now=25+i), 'cooldown')


if __name__ == '__main__':
    unittest.main()
