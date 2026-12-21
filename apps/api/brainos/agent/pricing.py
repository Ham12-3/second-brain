"""Token prices for cost tracking (USD per million tokens).

Snapshot of Anthropic list prices as of 2026-11. Check https://claude.com/pricing when a model
changes. Cache writes (5-minute TTL) cost 1.25x input. Unknown models are costed at 0 and
reported, rather than guessed.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from brainos.agent.model import Usage


@dataclass(frozen=True)
class Price:
    input: Decimal
    output: Decimal
    cache_read: Decimal

    @property
    def cache_write(self) -> Decimal:
        return self.input * Decimal("1.25")


def _p(i: str, o: str, r: str) -> Price:
    return Price(Decimal(i), Decimal(o), Decimal(r))


PRICES: dict[str, Price] = {
    "claude-fable-5-2": _p("8", "40", "0.20"),
    "claude-opus-5-5": _p("4", "20", "0.20"),
    "claude-opus-5": _p("5", "25", "0.50"),
    "claude-sonnet-5-5": _p("2", "10", "0.10"),
    "claude-sonnet-5": _p("2", "10", "0.20"),
    # Haiku 5.5: prompts up to 100K tokens; longer prompts cost more (not modelled).
    "claude-haiku-5-5": _p("0.10", "0.50", "0.01"),
}

_MILLION = Decimal(1_000_000)


def cost_usd(model: str, usage: Usage) -> Decimal | None:
    price = PRICES.get(model)
    if price is None:
        return None
    total = (
        usage.input_tokens * price.input
        + usage.output_tokens * price.output
        + usage.cache_read_tokens * price.cache_read
        + usage.cache_write_tokens * price.cache_write
    ) / _MILLION
    return total.quantize(Decimal("0.000001"))
