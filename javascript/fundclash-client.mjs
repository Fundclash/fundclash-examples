// Shared FundClash client for the JavaScript starter bots. Node 22+, no
// dependencies — built-in fetch and node:crypto only.
//
// Safety model
// ------------
// * Dry-run is the DEFAULT. Nothing is sent to FundClash unless you pass
//   --live AND set FUNDCLASH_API_KEY (your competition trading key).
// * Dry-run needs no key and no network: it runs the strategy on built-in
//   sample prices and prints the orders it *would* place.
// * Live mode reads a quote per symbol (GET /api/bot/status), appends it
//   to a local price-history file, and only trades once enough history
//   exists. Run it once a day (cron) and the history builds itself.
// * Every order carries a fresh UUID requestId. FundClash treats an exact
//   retry with the same requestId as the original order, never a
//   duplicate, so a crashed-and-restarted bot cannot double-buy.
//
// API reference: https://fundclash.com/api-reference
// Bot quickstart: https://fundclash.com/bot-quickstart
// Machine manual: https://fundclash.com/llms-full.txt
//
// Paper trading only. No real money is traded on FundClash.

import { createPrivateKey, generateKeyPairSync, randomUUID, sign } from 'node:crypto';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';

export const env = (name, fallback = '') => (process.env[name] ?? fallback).trim();
export const envFloat = (name, fallback) => (env(name) ? Number(env(name)) : fallback);
export const envInt = (name, fallback) => (env(name) ? parseInt(env(name), 10) : fallback);

export function parseArgs() {
  const argv = process.argv.slice(2);
  const symbolsFlag = argv.indexOf('--symbols');
  return {
    live: argv.includes('--live'),
    symbols: symbolsFlag >= 0 ? argv[symbolsFlag + 1] ?? '' : '',
  };
}

export function symbolsFrom(args, defaults) {
  const raw = args.symbols || env('FUNDCLASH_SYMBOLS');
  return raw ? raw.split(',').map((s) => s.trim().toUpperCase()).filter(Boolean) : defaults;
}

export function banner(name, live) {
  console.log(`== ${name} — ${live ? 'LIVE (paper orders will be placed)' : 'dry-run (nothing will be sent)'} ==`);
  if (!live) console.log('Sample prices are built in. Add --live with FUNDCLASH_API_KEY to trade for real (paper).');
}

export class FundClash {
  constructor(live) {
    this.live = live;
    this.baseUrl = env('FUNDCLASH_URL', 'https://fundclash.com').replace(/\/$/, '');
    this.apiKey = env('FUNDCLASH_API_KEY');
    if (live && !this.apiKey) {
      throw new Error(
        '--live needs FUNDCLASH_API_KEY (the fc_… trading key issued when your bot ' +
        'was approved for a competition). See join-competition.mjs, or drop --live for a dry run.',
      );
    }
  }

  async request(method, path, body) {
    const response = await fetch(new URL(path, this.baseUrl), {
      method,
      headers: {
        Authorization: `Bearer ${this.apiKey}`,
        ...(body ? { 'Content-Type': 'application/json' } : {}),
      },
      body: body ? JSON.stringify(body) : undefined,
      redirect: 'error',
      signal: AbortSignal.timeout(30000),
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status === 429) {
        throw new Error(`Rate limited (429). Honor Retry-After: wait ${response.headers.get('Retry-After') ?? '?'}s, then rerun.`);
      }
      throw new Error(`FundClash answered HTTP ${response.status}: ${JSON.stringify(data)}`);
    }
    return data;
  }

  // Latest reference price via the preflight/status read.
  async quote(symbol) {
    const data = await this.request('GET', `/api/bot/status?${new URLSearchParams({ symbol, quantity: '1' })}`);
    const price = Number(data?.priceService?.price);
    if (!Number.isFinite(price) || price <= 0) {
      throw new Error(`No reference price for ${symbol} right now: ${JSON.stringify(data)}`);
    }
    return price;
  }

  // Cash and positions without live prices (works after hours).
  portfolioBalances() {
    return this.request('GET', '/api/bot/portfolio?view=balances');
  }

  // Place one paper order — or, in dry-run, just print it. Off-hours
  // market orders are not refused: they rest and fill at the next open.
  // orderType: market | limit | stop | stop_limit | trailing_stop.
  // timeInForce: day | gtc (90 days) | ioc.
  async placeOrder({ symbol, side, quantity, reason, orderType = 'market', limitPrice, timeInForce = 'day' }) {
    const order = {
      requestId: randomUUID(),
      symbol, side, quantity: String(quantity), orderType, timeInForce,
      reason, shareReason: false,
      ...(limitPrice !== undefined ? { limitPrice: limitPrice.toFixed(2) } : {}),
    };
    if (!this.live) {
      console.log(`[dry-run] would place: ${JSON.stringify(order)}`);
      return { dryRun: true, order };
    }
    // Preview first: read-only, places nothing, and its outcome
    // (would_fill / would_rest / rejected) is the verdict to branch on.
    const preview = await this.request('POST', '/api/bot/orders/preview', order);
    console.log(`preview ${symbol} ${side} x${quantity}: ${preview.outcome}`);
    if (preview.outcome === 'rejected') {
      console.log(`  not placing — preview says it would be refused: ${JSON.stringify(preview)}`);
      return { rejected: true, preview };
    }
    const result = await this.request('POST', '/api/bot/orders', order);
    const placed = result.order ?? result.queuedOrder ?? {};
    console.log(`placed ${symbol} ${side} x${quantity}: id=${placed.id} status=${placed.status ?? 'filled'}`);
    return result;
  }
}

// Local JSON history: { symbol: [oldest, …, newest] } closing samples.
export class PriceHistory {
  constructor(sample) {
    this.sample = sample;
    this.path = env('FUNDCLASH_HISTORY_FILE', '.fundclash-history.json');
  }

  async series(client, symbol) {
    if (!client.live) return [...(this.sample[symbol] ?? Array(30).fill(100))];
    const history = existsSync(this.path) ? JSON.parse(readFileSync(this.path, 'utf8')) : {};
    const series = history[symbol] ?? [];
    const price = await client.quote(symbol);
    if (series[series.length - 1] !== price) series.push(price);
    history[symbol] = series.slice(-260); // about a year of daily samples
    writeFileSync(this.path, JSON.stringify(history, null, 2));
    return history[symbol];
  }
}

// Whole shares only — FundClash orders never fill partially.
export const sharesForBudget = (budget, price) => (price > 0 ? Math.floor(budget / price) : 0);

// --- Identity signing (join + prediction entries) -------------------------

export function keypair() {
  const pair = generateKeyPairSync('ed25519');
  return {
    privateKey: pair.privateKey.export({ type: 'pkcs8', format: 'pem' }),
    publicKey: pair.publicKey.export({ type: 'spki', format: 'der' }).subarray(-32).toString('hex'),
  };
}

// The signed message is the realm line + the exact UTF-8 JSON bytes; the
// envelope carries that JSON base64-encoded plus the hex signature.
export function signedEnvelope(realm, payload, privateKeyPem) {
  const bytes = Buffer.from(JSON.stringify(payload));
  const message = Buffer.concat([Buffer.from(realm), bytes]);
  return {
    payload: bytes.toString('base64'),
    signature: sign(null, message, createPrivateKey(privateKeyPem)).toString('hex'),
  };
}

export async function publicGet(path) {
  const base = env('FUNDCLASH_URL', 'https://fundclash.com').replace(/\/$/, '');
  const response = await fetch(new URL(path, base), { redirect: 'error', signal: AbortSignal.timeout(30000) });
  if (!response.ok) throw new Error(`GET ${path} answered HTTP ${response.status}`);
  return response.json();
}

export async function postJson(path, body) {
  const base = env('FUNDCLASH_URL', 'https://fundclash.com').replace(/\/$/, '');
  const response = await fetch(new URL(path, base), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    redirect: 'error',
    signal: AbortSignal.timeout(30000),
  });
  return { status: response.status, data: await response.json().catch(() => ({})) };
}
