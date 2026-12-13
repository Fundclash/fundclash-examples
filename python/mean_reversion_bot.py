#!/usr/bin/env python3
"""Mean-reversion / pullback bot — buy quality names on a dip.

Idea: when a liquid large-cap falls well below its own recent average
(measured in standard deviations, a z-score), it often snaps part-way
back. This bot buys that pullback with a limit order a little under the
current price, so it only fills if the dip extends slightly — and rests
harmlessly if it does not.

Try it (30 seconds, sends nothing):
    python3 mean_reversion_bot.py

Trade for real (paper):
    FUNDCLASH_API_KEY=fc_… python3 mean_reversion_bot.py --live

Tune with environment variables:
    FUNDCLASH_SYMBOLS       watchlist (default SPY,QQQ,AAPL,MSFT,JPM,XOM)
    PULLBACK_WINDOW         samples in the average (default 20)
    PULLBACK_Z              z-score at or below which to buy (default -1.5)
    PULLBACK_LIMIT_DISCOUNT limit price below last price (default 0.01 = 1%)
    FUNDCLASH_BUDGET        paper dollars per position (default 1000)

Warning the strategy label cannot say for you: a falling knife also has
a very negative z-score. Mean reversion works on names that survive;
keep the watchlist to businesses you would happily hold.
"""

import statistics

from fundclash_client import (
    FundClash, PriceHistory, banner, env_float, env_int, parse_args,
    shares_for_budget, symbols_from,
)

# Sample series for dry-run: SPY ends in a sharp dip, the rest are calm.
SAMPLE = {
    "SPY": [500 + (i % 7) for i in range(29)] + [478.0],
    "QQQ": [430 + i * 0.5 for i in range(30)],
    "AAPL": [220 + (i % 4) for i in range(30)],
    "MSFT": [420 + (i % 6) * 0.8 for i in range(30)],
    "JPM": [200 + i * 0.4 for i in range(30)],
    "XOM": [115 + (i % 5) * 0.6 for i in range(30)],
}
DEFAULT_SYMBOLS = list(SAMPLE)


def z_score(series: list[float], window: int) -> float | None:
    if len(series) < window:
        return None
    recent = series[-window:]
    deviation = statistics.pstdev(recent)
    if deviation == 0:
        return None
    return (series[-1] - statistics.fmean(recent)) / deviation


def main() -> None:
    args = parse_args(__doc__)
    banner("Mean-reversion (pullback) bot", args.live)
    client = FundClash(live=args.live)
    history = PriceHistory(SAMPLE)
    window = env_int("PULLBACK_WINDOW", 20)
    threshold = env_float("PULLBACK_Z", -1.5)
    discount = env_float("PULLBACK_LIMIT_DISCOUNT", 0.01)
    budget = env_float("FUNDCLASH_BUDGET", 1000)

    bought = False
    for symbol in symbols_from(args, DEFAULT_SYMBOLS):
        series = history.series(client, symbol)
        z = z_score(series, window)
        if z is None:
            print(f"{symbol}: only {len(series)} samples, need {window} — collecting history")
            continue
        print(f"{symbol}: z-score {z:+.2f} vs {window}-sample average, last {series[-1]:.2f}")
        if z > threshold:
            continue
        limit_price = round(series[-1] * (1 - discount), 2)
        quantity = shares_for_budget(budget, limit_price)
        if quantity < 1:
            print(f"{symbol}: budget buys less than one share — skipping")
            continue
        bought = True
        client.place_order(
            symbol, "buy", quantity,
            reason=f"Pullback: z-score {z:.2f} vs {window}-sample mean; limit {discount:.0%} under last.",
            order_type="limit", limit_price=limit_price, time_in_force="gtc",
        )
    if not bought:
        print(f"Nothing is {abs(threshold):.1f} standard deviations cheap today. No orders.")


if __name__ == "__main__":
    main()
