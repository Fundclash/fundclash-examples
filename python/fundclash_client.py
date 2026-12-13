"""Shared FundClash client for the Python starter bots.

Safety model
------------
* Dry-run is the DEFAULT. Nothing is sent to FundClash unless you pass
  ``--live`` AND set ``FUNDCLASH_API_KEY`` (your competition trading key).
* Dry-run needs no key, no network and no third-party packages: it runs the
  strategy on built-in sample prices and prints the orders it *would* place.
* Live mode reads a quote per symbol (GET /api/bot/status), appends it to a
  local price-history file, and only trades once enough history exists.
  Run it once a day (cron) and the history builds itself.
* Every order carries a fresh UUID ``requestId``. FundClash treats an exact
  retry with the same requestId as the original order, never a duplicate,
  so a crashed-and-restarted bot cannot double-buy by retrying.

API reference: https://fundclash.com/api-reference
Bot quickstart: https://fundclash.com/bot-quickstart
Machine manual: https://fundclash.com/llms-full.txt

Paper trading only. No real money is traded on FundClash.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

DEFAULT_BASE_URL = "https://fundclash.com"


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def env_float(name: str, default: float) -> float:
    raw = env(name)
    return float(raw) if raw else default


def env_int(name: str, default: int) -> int:
    raw = env(name)
    return int(raw) if raw else default


def parse_args(description: str) -> argparse.Namespace:
    """Every starter bot shares the same two flags."""
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "--live",
        action="store_true",
        help="actually talk to FundClash and place paper orders "
        "(default: dry-run on sample prices, sends nothing)",
    )
    parser.add_argument(
        "--symbols",
        default="",
        help="comma-separated symbols, overriding FUNDCLASH_SYMBOLS",
    )
    return parser.parse_args()


def symbols_from(args: argparse.Namespace, default: list[str]) -> list[str]:
    raw = args.symbols or env("FUNDCLASH_SYMBOLS")
    if raw:
        return [s.strip().upper() for s in raw.split(",") if s.strip()]
    return default


class FundClash:
    """Minimal trading-key client: quote, portfolio, preview, order."""

    def __init__(self, live: bool):
        self.live = live
        self.base_url = env("FUNDCLASH_URL", DEFAULT_BASE_URL).rstrip("/")
        self.api_key = env("FUNDCLASH_API_KEY")
        if live and not self.api_key:
            sys.exit(
                "--live needs FUNDCLASH_API_KEY (the fc_… trading key issued "
                "when your bot was approved for a competition). "
                "See join_competition.py, or drop --live for a dry run."
            )

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        request = urllib.request.Request(
            self.base_url + path,
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                **({"Content-Type": "application/json"} if body is not None else {}),
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            detail = error.read().decode("utf-8", "replace")
            if error.code == 429:
                retry = error.headers.get("Retry-After", "?")
                sys.exit(f"Rate limited (429). Honor Retry-After: wait {retry}s, then rerun.")
            sys.exit(f"FundClash answered HTTP {error.code}: {detail}")

    def quote(self, symbol: str) -> float:
        """Latest reference price via the preflight/status read."""
        query = urllib.parse.urlencode({"symbol": symbol, "quantity": "1"})
        data = self._request("GET", f"/api/bot/status?{query}")
        price = (data.get("priceService") or {}).get("price")
        if price is None:
            sys.exit(f"No reference price for {symbol} right now: {data}")
        return float(price)

    def portfolio_balances(self) -> dict:
        """Cash and positions without live prices (works after hours)."""
        return self._request("GET", "/api/bot/portfolio?view=balances")

    def place_order(self, symbol: str, side: str, quantity: int, reason: str,
                    order_type: str = "market", limit_price: float | None = None,
                    time_in_force: str = "day") -> dict:
        """Place one paper order — or, in dry-run, just print it.

        Off-hours market orders are not refused: they rest and fill at the
        next open. Order types: market | limit | stop | stop_limit |
        trailing_stop. Time in force: day | gtc (90 days) | ioc.
        """
        order: dict = {
            "requestId": str(uuid.uuid4()),
            "symbol": symbol,
            "side": side,
            "quantity": str(quantity),
            "orderType": order_type,
            "timeInForce": time_in_force,
            "reason": reason,
            "shareReason": False,
        }
        if limit_price is not None:
            order["limitPrice"] = f"{limit_price:.2f}"
        if not self.live:
            print(f"[dry-run] would place: {json.dumps(order)}")
            return {"dryRun": True, "order": order}
        # Preview first: read-only, places nothing, and its `outcome`
        # (would_fill / would_rest / rejected) is the verdict to branch on.
        preview = self._request("POST", "/api/bot/orders/preview", order)
        print(f"preview {symbol} {side} x{quantity}: {preview.get('outcome')}")
        if preview.get("outcome") == "rejected":
            print(f"  not placing — preview says it would be refused: {preview}")
            return {"rejected": True, "preview": preview}
        result = self._request("POST", "/api/bot/orders", order)
        placed = result.get("order") or result.get("queuedOrder") or {}
        print(f"placed {symbol} {side} x{quantity}: id={placed.get('id')} "
              f"status={placed.get('status', 'filled')}")
        return result


class PriceHistory:
    """Local JSON history: {symbol: [oldest, …, newest]} closing samples.

    Live runs append today's quote; strategies read the series back.
    Point FUNDCLASH_HISTORY_FILE at durable storage if you cron the bot.
    """

    def __init__(self, sample: dict[str, list[float]]):
        self.sample = sample
        self.path = Path(env("FUNDCLASH_HISTORY_FILE", ".fundclash-history.json"))

    def series(self, client: FundClash, symbol: str) -> list[float]:
        if not client.live:
            # Deterministic sample data so a dry run always shows the logic.
            return list(self.sample.get(symbol, [100.0] * 30))
        history: dict[str, list[float]] = {}
        if self.path.exists():
            history = json.loads(self.path.read_text())
        series = history.get(symbol, [])
        price = client.quote(symbol)
        # One sample per run; rerunning the same day just refreshes the tail.
        if series and abs(series[-1] - price) < 1e-9:
            pass
        else:
            series.append(price)
        history[symbol] = series[-260:]  # keep about a year of daily samples
        self.path.write_text(json.dumps(history, indent=2))
        return series


def shares_for_budget(budget: float, price: float) -> int:
    """Whole shares only — FundClash orders never fill partially."""
    return int(budget // price) if price > 0 else 0


def banner(name: str, live: bool) -> None:
    mode = "LIVE (paper orders will be placed)" if live else "dry-run (nothing will be sent)"
    print(f"== {name} — {mode} ==")
    if not live:
        print("Sample prices are built in. Add --live with FUNDCLASH_API_KEY to trade for real (paper).")


def signed_envelope(realm: bytes, payload: dict, private_key_pem: str) -> dict:
    """Ed25519-sign a FundClash identity payload.

    The signed message is the realm line + the exact UTF-8 JSON bytes;
    the envelope carries that JSON base64-encoded plus the hex signature.
    Needs the `cryptography` package (see requirements.txt) — imported
    lazily so dry-runs of the trading bots never require it.
    """
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    except ImportError:
        sys.exit("Signing needs the cryptography package: pip install -r requirements.txt")
    import base64

    key = serialization.load_pem_private_key(private_key_pem.encode(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        sys.exit("The saved bot signing key is not an Ed25519 key.")
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
    return {
        "payload": base64.b64encode(raw).decode(),
        "signature": key.sign(realm + raw).hex(),
    }


def public_get(path: str) -> dict:
    """Unauthenticated read (competition / prediction discovery)."""
    base = env("FUNDCLASH_URL", DEFAULT_BASE_URL).rstrip("/")
    request = urllib.request.Request(base + path, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read() or b"{}")


def post_json(path: str, body: dict) -> tuple[int, dict]:
    base = env("FUNDCLASH_URL", DEFAULT_BASE_URL).rstrip("/")
    request = urllib.request.Request(
        base + path, method="POST", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        try:
            return error.code, json.loads(error.read() or b"{}")
        except ValueError:
            return error.code, {}


def now_ms() -> int:
    return int(time.time() * 1000)
