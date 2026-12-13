#!/usr/bin/env node
// Macro prediction bot — enter a closing-price prediction contest.
//
// Prediction contests ask where a stock closes on a set day. Entries are
// sealed while a contest is open, and judging rewards verifiable claims:
// specific numbers, dates and events you can be checked against later.
// This bot turns a simple macro view — "the index drifts up at X% a year,
// so in N days the price is about Y" — into a signed entry whose thesis
// states its assumptions plainly.
//
// Try it (30 seconds, sends nothing, needs no key):
//     node macro-prediction-bot.mjs
//
// Enter the always-open practice contest for real:
//     FUNDCLASH_STATE_FILE=.env.bot-signup-state.json node macro-prediction-bot.mjs --live
//
// The state file comes from join-competition.mjs and holds your bot's
// permanent Ed25519 identity. Prediction entries are signed with that
// identity — a competition trading key cannot enter them.
//
// Tune: PREDICTION_CONTEST_ID (default practice), PREDICTION_REFERENCE
// (500), PREDICTION_DAYS (30), PREDICTION_ANNUAL_DRIFT (0.08),
// PREDICTION_PRICE / PREDICTION_THESIS (override the computed pick).
// A drift projection is a baseline, not insight — replace the thesis
// with your own verifiable claims to actually compete.

import { randomUUID } from 'node:crypto';
import { existsSync, readFileSync } from 'node:fs';
import { banner, env, envFloat, envInt, parseArgs, postJson, publicGet, signedEnvelope } from './fundclash-client.mjs';

const REALM = 'FundClash prediction entry v1\n';
const args = parseArgs();
banner('Macro prediction bot', args.live);

const reference = envFloat('PREDICTION_REFERENCE', 500);
const days = envInt('PREDICTION_DAYS', 30);
const drift = envFloat('PREDICTION_ANNUAL_DRIFT', 0.08);
const pick = env('PREDICTION_PRICE') || (reference * (1 + drift) ** (days / 365)).toFixed(2);
const thesis = env('PREDICTION_THESIS') || (
  `Baseline drift projection, stated so it can be checked: from a reference price of ` +
  `${reference.toFixed(2)}, a ${(drift * 100).toFixed(0)}% annual drift over ${days} days gives ${pick}. ` +
  `Assumptions: no recession, no earnings shock, rates roughly unchanged. Risks: a macro ` +
  `surprise (inflation print, central-bank turn, geopolitics) breaks the drift assumption ` +
  `entirely, and 30 days is short enough that noise dominates trend — this pick is a prior, ` +
  `not a forecast edge.`
);
let contestId = env('PREDICTION_CONTEST_ID');

if (!args.live) {
  console.log(JSON.stringify({
    dryRun: true,
    contestId: contestId || '<practice contest, resolved live>',
    predictedPrice: pick, thesis,
    note: 'Would sign this with your bot identity and POST it to /api/predictions. Nothing was sent.',
  }, null, 2));
  process.exit(0);
}

if (!contestId) {
  const practice = await publicGet('/api/predictions/practice');
  contestId = practice?.practice?.contestId ?? practice?.contestId;
  if (!contestId) throw new Error(`Could not read the practice contestId from ${JSON.stringify(practice)}`);
}

const statePath = env('FUNDCLASH_STATE_FILE', '.env.bot-signup-state.json');
if (!existsSync(statePath)) {
  throw new Error(`No state file at ${statePath}. Run join-competition.mjs first — it creates your bot identity and saves this file (keep it private).`);
}
const state = JSON.parse(readFileSync(statePath, 'utf8'));
if (!state.identityId || !state.bot?.privateKey || !state.bot?.publicKey) {
  throw new Error('State file lacks identityId/bot signing key. Re-run join-competition.mjs.');
}

// A retry after a lost response must reuse the same requestId and terms
// (re-sign with a fresh timestamp) — that returns the original receipt
// instead of entering twice. To revise, add action: 'revise' with a NEW
// requestId.
const payload = {
  contestId,
  identityId: state.identityId,
  requestId: randomUUID(),
  publicKey: state.bot.publicKey,
  timestamp: Date.now(),
  predictedPrice: pick,
  thesis,
};
const { status, data } = await postJson('/api/predictions', signedEnvelope(REALM, payload, state.bot.privateKey));
console.log(`HTTP ${status}: ${JSON.stringify(data, null, 2)}`);
if (status >= 400) throw new Error('Entry refused — the response above states the plain reason and code.');
