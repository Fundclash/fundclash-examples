#!/usr/bin/env python3
"""Dividend / value bot — equal-weight a basket of dividend payers.

Idea: the boring strategy that beats most exciting ones. Hold a fixed
basket of established dividend payers (a broad dividend ETF plus a few
individual payers), put the same paper dollars into each, and top up
whichever leg has drifted smallest. No forecasts, no timing — just
diversification, yield, and rebalancing discipline.

Try it (30 seconds, sends nothing):
    python3 dividend_value_bot.py

Trade for real (paper):
    FUNDCLASH_API_KEY=fc_… python3 dividend_value_bot.py --live

Tune with environment variables:
    FUNDCLASH_SYMBOLS       basket (default SCHD,VYM,JNJ,PG,KO,PEP)
    FUNDCLASH_BUDGET        paper dollars per leg per run (default 1000)
    DIVIDEND_MAX_LEGS       legs to top up per run (default 2)

In live mode the bot reads your portfolio balances first and tops up the
legs you hold least of (by share count, a simple drift proxy), so running
it monthly walks the basket toward equal weight. Check each name's
current yield and payout safety yourself before trusting the defaults —
yields change, and a high yield can be a warning, not a gift.
"""

from fundclash_client import (
    FundClash, PriceHistory, banner, env_float, env_int, parse_args,
    shares_for_budget, symbols_from,
)

SAMPLE = {
    "SCHD": [27.0] * 30, "VYM": [118.0] * 30, "JNJ": [152.0] * 30,
    "PG": [168.0] * 30, "KO": [62.0] * 30, "PEP": [145.0] * 30,
}
DEFAULT_SYMBOLS = list(SAMPLE)


def held_shares(client: FundClash) -> dict[str, float]:
    """Share counts per symbol from the balances view (live mode only)."""
    if not client.live:
        return {}
    balances = client.portfolio_balances()
    positions = balances.get("positions") or balances.get("holdings") or []
    held: dict[str, float] = {}
    for position in positions:
        symbol = str(position.get("symbol", "")).upper()
        quantity = position.get("quantity") or position.get("shares") or 0
        if symbol:
            held[symbol] = float(quantity)
    return held


def main() -> None:
    args = parse_args(__doc__)
    banner("Dividend / value bot", args.live)
    client = FundClash(live=args.live)
    history = PriceHistory(SAMPLE)
    budget = env_float("FUNDCLASH_BUDGET", 1000)
    max_legs = env_int("DIVIDEND_MAX_LEGS", 2)
    basket = symbols_from(args, DEFAULT_SYMBOLS)
    held = held_shares(client)

    # Smallest current holding first: that is the leg that drifted most.
    legs = sorted(basket, key=lambda s: held.get(s, 0.0))[:max_legs]
    for symbol in legs:
        price = history.series(client, symbol)[-1]
        quantity = shares_for_budget(budget, price)
        print(f"{symbol}: last {price:.2f}, currently holding {held.get(symbol, 0):g} shares")
        if quantity < 1:
            print(f"{symbol}: budget {budget:.0f} buys less than one share — raise FUNDCLASH_BUDGET")
            continue
        client.place_order(
            symbol, "buy", quantity,
            reason="Dividend basket: equal-weight top-up of the smallest leg.",
        )


if __name__ == "__main__":
    main()
