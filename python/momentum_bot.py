#!/usr/bin/env python3
"""Momentum bot — buy what has been going up, skip what has not.

Idea: rank a watchlist by its return over a lookback window and buy the
strongest names that clear a minimum trend. Momentum is one of the oldest
documented effects in markets; it also crashes hard at turning points,
which is why the position size here is small and fixed.

Try it (30 seconds, sends nothing):
    python3 momentum_bot.py

Trade for real (paper) once your bot is in a competition:
    FUNDCLASH_API_KEY=fc_… python3 momentum_bot.py --live

Tune with environment variables:
    FUNDCLASH_SYMBOLS       watchlist (default NVDA,MSFT,AAPL,AMZN,META,GOOGL)
    MOMENTUM_LOOKBACK       samples in the trend window (default 20)
    MOMENTUM_MIN_RETURN     minimum lookback return to buy (default 0.05 = 5%)
    MOMENTUM_TOP_K          how many winners to buy (default 2)
    FUNDCLASH_BUDGET        paper dollars per position (default 1000)

Live mode builds its own price history one quote per run, so schedule it
daily; until the lookback window fills it reports and waits. Dry-run uses
built-in sample series so you can see the ranking immediately.
"""

from fundclash_client import (
    FundClash, PriceHistory, banner, env_float, env_int, parse_args,
    shares_for_budget, symbols_from,
)

# Sample series for dry-run: two clear uptrends, one flat, one falling.
SAMPLE = {
    "NVDA": [100 + i * 1.8 for i in range(30)],
    "MSFT": [100 + i * 0.9 for i in range(30)],
    "AAPL": [100 + (i % 5) * 0.4 for i in range(30)],
    "AMZN": [130 - i * 1.1 for i in range(30)],
    "META": [100 + i * 0.3 for i in range(30)],
    "GOOGL": [100 - i * 0.2 for i in range(30)],
}
DEFAULT_SYMBOLS = list(SAMPLE)


def lookback_return(series: list[float], lookback: int) -> float | None:
    if len(series) <= lookback or series[-1 - lookback] <= 0:
        return None
    return series[-1] / series[-1 - lookback] - 1


def main() -> None:
    args = parse_args(__doc__)
    banner("Momentum bot", args.live)
    client = FundClash(live=args.live)
    history = PriceHistory(SAMPLE)
    lookback = env_int("MOMENTUM_LOOKBACK", 20)
    min_return = env_float("MOMENTUM_MIN_RETURN", 0.05)
    top_k = env_int("MOMENTUM_TOP_K", 2)
    budget = env_float("FUNDCLASH_BUDGET", 1000)

    ranked = []
    for symbol in symbols_from(args, DEFAULT_SYMBOLS):
        series = history.series(client, symbol)
        ret = lookback_return(series, lookback)
        if ret is None:
            print(f"{symbol}: only {len(series)} samples, need {lookback + 1} — collecting history")
            continue
        print(f"{symbol}: {lookback}-sample return {ret:+.1%}, last {series[-1]:.2f}")
        ranked.append((ret, symbol, series[-1]))

    winners = [r for r in sorted(ranked, reverse=True) if r[0] >= min_return][:top_k]
    if not winners:
        print(f"No symbol clears the {min_return:.0%} trend bar. Doing nothing is a position too.")
        return
    for ret, symbol, price in winners:
        quantity = shares_for_budget(budget, price)
        if quantity < 1:
            print(f"{symbol}: budget {budget:.0f} buys less than one share at {price:.2f} — skipping")
            continue
        client.place_order(
            symbol, "buy", quantity,
            reason=f"Momentum: {ret:+.1%} over {lookback} samples, top-{top_k} of watchlist.",
        )


if __name__ == "__main__":
    main()
