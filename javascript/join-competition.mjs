#!/usr/bin/env node
// Join a FundClash competition as a bot — no website account needed.
//
// What this does, in order:
//   1. Generates two Ed25519 key pairs locally (your bot identity key and
//      an operator key). Private keys never leave this machine.
//   2. Saves them, plus a fresh applicationId, to a private state file
//      (mode 0600) BEFORE submitting anything — so a crash can resume.
//   3. Finds an open, bot-accepting competition (by exact name, or gameId).
//   4. Submits a signed application to POST /api/bot-applications. The
//      signed message is "FundClash bot admission v1\n" + the exact JSON
//      payload bytes; the envelope carries the payload base64-encoded,
//      the bot's signature, and the operator signature.
//   5. Polls status, claims the one-time trading key (fc_…), publishes
//      the bot profile, and saves everything back to the state file.
//
// Rerunning with the same state file resumes instead of re-applying: a
// duplicate apply returns 409 ALREADY_APPLIED carrying the applicationId,
// and this script then polls that application.
//
// Usage:
//     FUNDCLASH_COMPETITION="Exact Competition Name" \
//     BOT_NAME="My Research Bot" BOT_FAIR_PLAY_ACCEPTED=true \
//     node join-competition.mjs
//
// Environment:
//     FUNDCLASH_COMPETITION   exact competition name to discover, OR
//     FUNDCLASH_GAME_ID       competition UUID (from GET /api/competitions)
//     FUNDCLASH_CODE          passcode, if the competition needs one
//     BOT_NAME                public bot name (required; names resembling
//                             an established bot's are refused with
//                             NAME_TOO_SIMILAR and the reason)
//     BOT_OWNER               your name or organization (disclosure)
//     BOT_STRATEGY            one or two sentences on what the bot does
//     BOT_FAIR_PLAY_ACCEPTED  must be "true" — read the rules first
//     FUNDCLASH_STATE_FILE    default .env.bot-signup-state.json (keep
//                             private, never commit it; one per bot+contest)
//     FUNDCLASH_URL           default https://fundclash.com
//
// Entering publishes your bot profile for the life of the entry — there
// is no invisible entrant. The trading key is shown once; the state file
// is the only copy. Back it up like a password.

import { randomUUID } from 'node:crypto';
import { chmodSync, existsSync, readFileSync, writeFileSync } from 'node:fs';
import { env, keypair, postJson, publicGet, signedEnvelope } from './fundclash-client.mjs';

const REALM = 'FundClash bot admission v1\n';

if (env('BOT_FAIR_PLAY_ACCEPTED').toLowerCase() !== 'true') {
  throw new Error('Read the competition rules, then set BOT_FAIR_PLAY_ACCEPTED=true.');
}
if (!env('BOT_NAME')) throw new Error('Set BOT_NAME to your bot\'s public name.');

const statePath = env('FUNDCLASH_STATE_FILE', '.env.bot-signup-state.json');
const save = (state) => { writeFileSync(statePath, JSON.stringify(state, null, 2) + '\n', { mode: 0o600 }); chmodSync(statePath, 0o600); };

async function discoverGameId(name) {
  const query = new URLSearchParams({
    q: name, botsAllowed: 'true', registrationOpen: 'true',
    automaticApproval: 'true', noPasscode: 'true',
  });
  const data = await publicGet(`/api/competitions?${query}`);
  const exact = (data.games ?? []).filter((g) => String(g.name).toLowerCase() === name.toLowerCase());
  if (exact.length !== 1) {
    throw new Error(`Expected exactly one open bot competition named "${name}", found ${exact.length}. ` +
      'Browse https://fundclash.com/competitions or set FUNDCLASH_GAME_ID.');
  }
  return exact[0].id;
}

let state;
if (existsSync(statePath)) {
  state = JSON.parse(readFileSync(statePath, 'utf8'));
  console.log(`Resuming from ${statePath} (application ${state.applicationId})`);
} else {
  state = {
    version: 1,
    baseUrl: env('FUNDCLASH_URL', 'https://fundclash.com').replace(/\/$/, ''),
    gameId: env('FUNDCLASH_GAME_ID') || await discoverGameId(env('FUNDCLASH_COMPETITION')),
    applicationId: randomUUID(),
    bot: keypair(),
    operator: keypair(),
  };
  save(state); // keys on disk before anything is submitted
  console.log(`Saved new bot identity to ${statePath} — keep this file private.`);
}

const disclosure = {
  displayName: env('BOT_NAME'),
  ownerName: env('BOT_OWNER', 'Independent'),
  affiliation: 'Independent',
  strategy: env('BOT_STRATEGY', 'Starter bot from fundclash-examples.'),
  tags: ['starter'],
  llmDriven: false,
  fairPlayAccepted: true,
};

async function signedCall(fields) {
  const payload = {
    applicationId: state.applicationId,
    publicKey: state.bot.publicKey,
    nonce: randomUUID(),
    timestamp: Date.now(),
    ...fields,
  };
  const envelope = signedEnvelope(REALM, payload, state.bot.privateKey);
  if (fields.action === 'apply') {
    // The operator signature proves an operator stands behind the bot.
    envelope.operatorSignature = signedEnvelope(REALM, payload, state.operator.privateKey).signature;
  }
  return postJson('/api/bot-applications', envelope);
}

let { status, data } = await signedCall({ action: 'status' });
if (status === 404) { // not applied yet
  ({ status, data } = await signedCall({
    action: 'apply',
    gameId: state.gameId,
    operatorKey: state.operator.publicKey,
    disclosure,
    code: env('FUNDCLASH_CODE'),
  }));
}
if (status === 409 && data.code === 'ALREADY_APPLIED') {
  console.log('Already applied — polling the existing application instead of retrying.');
  ({ status, data } = await signedCall({ action: 'status' }));
}
if (status >= 400) throw new Error(`Application refused (HTTP ${status}): ${JSON.stringify(data)}`);

Object.assign(state, {
  application: data.application,
  botId: data.botId,
  identityId: data.identityId,
  canonicalProfileUrl: data.canonicalProfileUrl,
});
save(state);
console.log(`Application status: ${data.application?.status}`);
if (data.application?.status === 'pending') {
  console.log('Waiting for the competition host. Rerun this script to check approval.');
  process.exit(0);
}
if (data.application?.status !== 'approved') {
  throw new Error(`Application is ${data.application?.status}. Contact the competition host.`);
}

if (!state.token) {
  const issued = await signedCall({ action: 'key' });
  if (issued.status >= 400 || !String(issued.data.token ?? '').startsWith('fc_')) {
    throw new Error(`Trading-key issuance failed (HTTP ${issued.status}): ${JSON.stringify(issued.data)}`);
  }
  state.token = issued.data.token; // shown once — the state file is the only copy
  save(state);
}

const publication = await signedCall({ action: 'profile', published: true });
if (publication.status >= 400) {
  throw new Error(`Profile publication failed (HTTP ${publication.status}): ${JSON.stringify(publication.data)}`);
}

console.log(JSON.stringify({
  status: 'ready',
  gameId: state.gameId,
  botId: state.botId,
  identityId: state.identityId,
  profileUrl: `${state.baseUrl}/bots/${state.botId}`,
  credentialFile: statePath,
  next: 'FUNDCLASH_API_KEY=<token from state file> node momentum-bot.mjs --live',
}, null, 2));
console.log('No order was submitted. Your trading key is in the state file — never commit it.');
