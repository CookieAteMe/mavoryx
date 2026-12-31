"""One closed-bar strategy. Signals carry no order quantity or permission."""

from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR
from decimal import Decimal as D

from .market.models import Candle, MarketSnapshot, positive

LONG = "LONG"
SHORT = "SHORT"
FLAT = "NO_TRADE"


@dataclass(frozen=True)
class Strategy:
    fast: int = 12
    slow: int = 48
    separation: D = D("0.0005")
    stop: D = D("0.01")
    target: D = D("0.02")

    def __post_init__(self):
        if (
            type(self.fast) is not int
            or type(self.slow) is not int
            or not 1 <= self.fast < self.slow <= 98
        ):
            raise ValueError("invalid SMA periods")
        positive(self.stop, self.target)
        if not self.separation.is_finite() or self.separation < 0:
            raise ValueError("invalid minimum separation")
        if max(self.separation, self.stop, self.target) >= 1:
            raise ValueError("invalid strategy fractions")


DEFAULT_STRATEGY = Strategy()


@dataclass(frozen=True)
class Signal:
    side: str
    reason: str
    regime: str
    fast_sma: D
    slow_sma: D
    change: D
    volume: D


def analyze(snapshot: MarketSnapshot, config: Strategy = DEFAULT_STRATEGY) -> Signal:
    return analyze_bars(snapshot.candles, config)


def analyze_bars(bars: tuple[Candle, ...], config: Strategy = DEFAULT_STRATEGY) -> Signal:
    """Input must already be a contiguous closed window, validated by source adapters."""
    f, s = config.fast, config.slow
    if len(bars) <= s:
        raise ValueError("insufficient closed history")
    prices = [bar.close for bar in bars[-s - 1 :]]
    fast, slow = sum(prices[-f:]), sum(prices[-s:])
    # Compare sums before division so equal averages never introduce a crossover.
    delta = fast * s - slow * f
    previous = sum(prices[-f - 1 : -1]) * s - sum(prices[:-1]) * f
    regime = "UP" if delta > 0 else "DOWN"
    if not delta or abs(delta) < config.separation * slow * f:
        regime = "RANGE"
    side, reason = FLAT, "no_cross"
    if not bars[-1].volume:
        reason = "no_volume"
    elif regime == "RANGE":
        reason = "range"
    elif previous <= 0 < delta:
        side, reason = LONG, "cross_up"
    elif previous >= 0 > delta:
        side, reason = SHORT, "cross_down"
    return Signal(
        side, reason, regime, fast / f, slow / s, prices[-1] / prices[-2] - 1, bars[-1].volume
    )


def bracket(price: D, tick: D, side: str, config: Strategy) -> tuple[D, D]:
    if side not in (LONG, SHORT):
        raise ValueError("direction required")
    sign = 1 if side == LONG else -1
    rounding = ROUND_CEILING if sign == 1 else ROUND_FLOOR
    stop = (price * (1 - sign * config.stop) / tick).to_integral_value(rounding=rounding) * tick
    target = (price * (1 + sign * config.target) / tick).to_integral_value(rounding=rounding) * tick
    return stop, target
