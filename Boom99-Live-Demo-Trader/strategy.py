"""Signal state machine; no Deriv credentials or network access here."""
import time
from dataclasses import dataclass


def ema(previous, value, period):
    return value if previous is None else previous + (2.0 / (period + 1)) * (value - previous)


@dataclass
class Strategy:
    cooldown_seconds: float = 30.0
    pump_ticks: int = 3
    reversal_ticks: int = 3
    previous: float | None = None
    ema_fast: float | None = None
    ema_slow: float | None = None
    seen: int = 0
    up_run: int = 0
    down_run: int = 0
    cooldown_until: float | None = None
    pending: bool = False

    def reset(self):
        self.previous = self.ema_fast = self.ema_slow = None
        self.seen = self.up_run = self.down_run = 0
        self.cooldown_until = None
        self.pending = False

    def tick(self, price, now=None):
        """Return a status: warmup/pump/cooldown/wait/signal/idle."""
        now = time.monotonic() if now is None else now
        old = self.previous
        self.previous = price
        self.ema_fast = ema(self.ema_fast, price, 8)
        self.ema_slow = ema(self.ema_slow, price, 21)
        self.seen += 1
        if old is None:
            return 'warmup'

        if price > old:
            self.up_run += 1
            self.down_run = 0
        elif price < old:
            self.down_run += 1
            self.up_run = 0
        else:
            self.up_run = self.down_run = 0

        if self.seen < 21:
            return 'warmup'
        if not self.pending:
            if self.up_run >= self.pump_ticks:
                self.pending = True
                self.cooldown_until = now + self.cooldown_seconds
                self.down_run = 0
                return 'pump'
            return 'idle'
        if now < self.cooldown_until:
            self.down_run = 0  # only count downward ticks AFTER the cooldown
            return 'cooldown'
        if self.down_run >= self.reversal_ticks and self.ema_fast < self.ema_slow:
            self.pending = False
            self.up_run = self.down_run = 0
            return 'signal'
        return 'wait'


def next_stake(profit):
    """Wins reset to $4; losses or break-even -> $6."""
    return 4.0 if profit > 0 else 6.0
