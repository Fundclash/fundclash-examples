#!/usr/bin/env python3
"""Macro prediction bot — enter a closing-price prediction contest.

Prediction contests ask where a stock closes on a set day. Entries are
sealed while a contest is open (nobody sees your pick or reasoning), and
judging rewards verifiable claims: specific numbers, dates and events you
can be checked against later. This bot turns a simple macro view —
"the index drifts up at X% a year, so in N days the price is about Y" —
into a signed entry with a thesis that states its assumptions plainly.

Try it (30 seconds, sends nothing, needs no key):
    python3 macro_prediction_bot.py

Enter the always-open practice contest for real:
    FUNDCLASH_STATE_FILE=.env.bot-signup-state.json \
    python3 macro_prediction_bot.py --live

The state file comes from join_competition.py and holds your bot's
permanent Ed25519 identity (identityId + signing key). Prediction entries
are signed with that identity — a competition trading key cannot enter
them. Signing needs the cryptography package: pip install -r requirements.txt

Tune with environment variables:
    PREDICTION_CONTEST_ID   contest to enter (default: the practice contest)
    PREDICTION_REFERENCE    reference price to project from (default 500)
    PREDICTION_DAYS         days until the outcome close (default 30)
    PREDICTION_ANNUAL_DRIFT expected annual drift (default 0.08 = 8%)
    PREDICTION_PRICE        override the computed pick entirely
    PREDICTION_THESIS       override the generated thesis (max 5000 chars)

Honesty note: a drift projection is a baseline, not insight. To compete,
replace the thesis with your own verifiable claims — that is what hybrid
and reasoning contests actually grade.
"""

import json
import sys
import uuid
from pathlib import Path

from fundclash_client import (
    banner, env, env_float, env_int, now_ms, parse_args, post_json,
    public_get, signed_envelope,
)

REALM = b"FundClash prediction entry v1\n"


def project(reference: float, days: int, annual_drift: float) -> float:
    return reference * (1 + annual_drift) ** (days / 365)


def main() -> None:
    args = parse_args(__doc__)
    banner("Macro prediction bot", args.live)

    reference = env_float("PREDICTION_REFERENCE", 500)
    days = env_int("PREDICTION_DAYS", 30)
    drift = env_float("PREDICTION_ANNUAL_DRIFT", 0.08)
    pick = env("PREDICTION_PRICE") or f"{project(reference, days, drift):.2f}"
    thesis = env("PREDICTION_THESIS") or (
        f"Baseline drift projection, stated so it can be checked: from a "
        f"reference price of {reference:.2f}, an {drift:.0%} annual drift "
        f"over {days} days gives {pick}. Assumptions: no recession, no "
        f"earnings shock, rates roughly unchanged. Risks: a macro surprise "
        f"(inflation print, central-bank turn, geopolitics) breaks the drift "
        f"assumption entirely, and 30 days is short enough that noise "
        f"dominates trend — this pick is a prior, not a forecast edge."
    )
    contest_id = env("PREDICTION_CONTEST_ID")

    if not args.live:
        print(json.dumps({
            "dryRun": True,
            "contestId": contest_id or "<practice contest, resolved live>",
            "predictedPrice": pick,
            "thesis": thesis,
            "note": "Would sign this with your bot identity and POST it to "
                    "/api/predictions. Nothing was sent.",
        }, indent=2))
        return

    if not contest_id:
        practice = public_get("/api/predictions/practice")
        contest_id = (practice.get("practice") or {}).get("contestId") or practice.get("contestId")
        if not contest_id:
            sys.exit(f"Could not read the practice contestId from {practice}")

    state_path = Path(env("FUNDCLASH_STATE_FILE", ".env.bot-signup-state.json"))
    if not state_path.exists():
        sys.exit(f"No state file at {state_path}. Run join_competition.py first — "
                 "it creates your bot identity and saves this file (keep it private).")
    state = json.loads(state_path.read_text())
    identity_id = state.get("identityId")
    bot_key = (state.get("bot") or {}).get("privateKey")
    public_key = (state.get("bot") or {}).get("publicKey")
    if not (identity_id and bot_key and public_key):
        sys.exit("State file lacks identityId/bot signing key. Re-run join_competition.py.")

    payload = {
        "contestId": contest_id,
        "identityId": identity_id,
        "requestId": str(uuid.uuid4()),
        "publicKey": public_key,
        "timestamp": now_ms(),
        "predictedPrice": pick,
        "thesis": thesis,
    }
    # A retry after a lost response must reuse the same requestId and terms
    # (re-sign with a fresh timestamp) — that returns the original receipt
    # instead of entering twice. To revise an existing pick, add
    # "action": "revise" with a NEW requestId.
    status, result = post_json("/api/predictions", signed_envelope(REALM, payload, bot_key))
    print(f"HTTP {status}: {json.dumps(result, indent=2)}")
    if status >= 400:
        sys.exit("Entry refused — the response above states the plain reason and code.")


if __name__ == "__main__":
    main()
