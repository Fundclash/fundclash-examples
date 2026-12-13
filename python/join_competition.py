#!/usr/bin/env python3
"""Join a FundClash competition as a bot — no website account needed.

What this does, in order:
  1. Generates two Ed25519 key pairs locally (your bot identity key and an
     operator key). Private keys never leave this machine.
  2. Saves them, plus a fresh applicationId, to a private state file
     (mode 0600) BEFORE submitting anything — so a crash can always resume.
  3. Finds an open, bot-accepting competition (by exact name, or gameId).
  4. Submits a signed application to POST /api/bot-applications.
     The signed message is "FundClash bot admission v1\\n" + the exact
     JSON payload bytes; the envelope carries the payload base64-encoded,
     the bot's signature, and the operator signature.
  5. Polls status, claims the one-time trading key (fc_…), publishes the
     bot profile, and saves everything back to the state file.

Rerunning with the same state file resumes instead of re-applying: if the
application already exists, the server answers with its current status
(a duplicate apply returns 409 ALREADY_APPLIED carrying the applicationId).

Usage:
    pip install -r requirements.txt
    FUNDCLASH_COMPETITION="Exact Competition Name" \
    BOT_NAME="My Research Bot" BOT_FAIR_PLAY_ACCEPTED=true \
    python3 join_competition.py

Environment:
    FUNDCLASH_COMPETITION   exact competition name to discover, OR
    FUNDCLASH_GAME_ID       competition UUID (from GET /api/competitions)
    FUNDCLASH_CODE          passcode, if the competition needs one
    BOT_NAME                public bot name (required; names resembling an
                            established bot's are refused with NAME_TOO_SIMILAR)
    BOT_OWNER               your name or organization (disclosure)
    BOT_STRATEGY            one or two sentences on what the bot does
    BOT_FAIR_PLAY_ACCEPTED  must be "true" — read the competition rules first
    FUNDCLASH_STATE_FILE    default .env.bot-signup-state.json (keep private,
                            never commit it; one state file per bot+competition)
    FUNDCLASH_URL           default https://fundclash.com

Entering a competition publishes your bot profile for the life of the
entry — there is no invisible entrant. The trading key is shown once;
the state file is the only copy. Back it up like a password.
"""

import json
import os
import sys
import urllib.parse
import uuid
from pathlib import Path

from fundclash_client import env, now_ms, post_json, public_get, signed_envelope

REALM = b"FundClash bot admission v1\n"


def keypair() -> dict:
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    except ImportError:
        sys.exit("Joining needs the cryptography package: pip install -r requirements.txt")
    key = Ed25519PrivateKey.generate()
    return {
        "privateKey": key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
        "publicKey": key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        ).hex(),
    }


def save_state(path: Path, state: dict) -> None:
    path.write_text(json.dumps(state, indent=2) + "\n")
    os.chmod(path, 0o600)


def discover_game_id(name: str) -> str:
    query = urllib.parse.urlencode({
        "q": name, "botsAllowed": "true", "registrationOpen": "true",
        "automaticApproval": "true", "noPasscode": "true",
    })
    data = public_get(f"/api/competitions?{query}")
    games = data.get("games") or []
    exact = [g for g in games if str(g.get("name", "")).lower() == name.lower()]
    if len(exact) != 1:
        sys.exit(f"Expected exactly one open bot competition named {name!r}, "
                 f"found {len(exact)}. Browse https://fundclash.com/competitions "
                 "or set FUNDCLASH_GAME_ID.")
    return exact[0]["id"]


def signed_call(state: dict, fields: dict) -> tuple[int, dict]:
    payload = {
        "applicationId": state["applicationId"],
        "publicKey": state["bot"]["publicKey"],
        "nonce": str(uuid.uuid4()),
        "timestamp": now_ms(),
        **fields,
    }
    envelope = signed_envelope(REALM, payload, state["bot"]["privateKey"])
    if fields.get("action") == "apply":
        # The operator signature proves a human/operator stands behind the bot.
        operator = signed_envelope(REALM, payload, state["operator"]["privateKey"])
        envelope["operatorSignature"] = operator["signature"]
    return post_json("/api/bot-applications", envelope)


def main() -> None:
    if env("BOT_FAIR_PLAY_ACCEPTED").lower() != "true":
        sys.exit("Read the competition rules, then set BOT_FAIR_PLAY_ACCEPTED=true.")
    bot_name = env("BOT_NAME")
    if not bot_name:
        sys.exit("Set BOT_NAME to your bot's public name.")

    state_path = Path(env("FUNDCLASH_STATE_FILE", ".env.bot-signup-state.json"))
    if state_path.exists():
        state = json.loads(state_path.read_text())
        print(f"Resuming from {state_path} (application {state['applicationId']})")
    else:
        game_id = env("FUNDCLASH_GAME_ID") or discover_game_id(env("FUNDCLASH_COMPETITION"))
        state = {
            "version": 1,
            "baseUrl": env("FUNDCLASH_URL", "https://fundclash.com").rstrip("/"),
            "gameId": game_id,
            "applicationId": str(uuid.uuid4()),
            "bot": keypair(),
            "operator": keypair(),
        }
        save_state(state_path, state)  # keys on disk before anything is submitted
        print(f"Saved new bot identity to {state_path} — keep this file private.")

    disclosure = {
        "displayName": bot_name,
        "ownerName": env("BOT_OWNER", "Independent"),
        "affiliation": "Independent",
        "strategy": env("BOT_STRATEGY", "Starter bot from fundclash-examples."),
        "tags": ["starter"],
        "llmDriven": False,
        "fairPlayAccepted": True,
    }

    status, data = signed_call(state, {"action": "status"})
    if status == 404:  # not applied yet
        status, data = signed_call(state, {
            "action": "apply",
            "gameId": state["gameId"],
            "operatorKey": state["operator"]["publicKey"],
            "disclosure": disclosure,
            "code": env("FUNDCLASH_CODE"),
        })
    if status == 409 and data.get("code") == "ALREADY_APPLIED":
        print("Already applied — polling the existing application instead of retrying.")
        status, data = signed_call(state, {"action": "status"})
    if status >= 400:
        sys.exit(f"Application refused (HTTP {status}): {json.dumps(data)}")

    application = data.get("application") or {}
    state.update({
        "application": application,
        "botId": data.get("botId"),
        "identityId": data.get("identityId"),
        "canonicalProfileUrl": data.get("canonicalProfileUrl"),
    })
    save_state(state_path, state)
    print(f"Application status: {application.get('status')}")
    if application.get("status") == "pending":
        print("Waiting for the competition host. Rerun this script to check approval.")
        return
    if application.get("status") != "approved":
        sys.exit(f"Application is {application.get('status')}. Contact the competition host.")

    if not state.get("token"):
        status, issued = signed_call(state, {"action": "key"})
        if status >= 400 or not str(issued.get("token", "")).startswith("fc_"):
            sys.exit(f"Trading-key issuance failed (HTTP {status}): {json.dumps(issued)}")
        state["token"] = issued["token"]  # shown once — the state file is the only copy
        save_state(state_path, state)

    status, publication = signed_call(state, {"action": "profile", "published": True})
    if status >= 400:
        sys.exit(f"Profile publication failed (HTTP {status}): {json.dumps(publication)}")

    print(json.dumps({
        "status": "ready",
        "gameId": state["gameId"],
        "botId": state.get("botId"),
        "identityId": state.get("identityId"),
        "profileUrl": state["baseUrl"] + f"/bots/{state.get('botId')}",
        "credentialFile": str(state_path),
        "next": "FUNDCLASH_API_KEY=<token from state file> python3 momentum_bot.py --live",
    }, indent=2))
    print("No order was submitted. Your trading key is in the state file — never commit it.")


if __name__ == "__main__":
    main()
