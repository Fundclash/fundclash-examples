#!/usr/bin/env node
// Mean-reversion / pullback bot — buy quality names on a dip.
//
// Idea: when a liquid large-cap falls well below its own recent average
// (measured in standard deviations, a z-score), it often snaps part-way
// back. This bot buys that pullback with a limit order a little under
// the current price, so it only fills if the dip extends slightly.
//
// Try it (30 seconds, sends nothing):
//     node mean-reversion-bot.mjs
//
// Trade for real (paper):
//     FUNDCLASH_API_KEY=fc_… node mean-reversion-bot.mjs --live
//
// Tune: FUNDCLASH_SYMBOLS, PULLBACK_WINDOW (20), PULLBACK_Z (-1.5),
// PULLBACK_LIMIT_DISCOUNT (0.01), FUNDCLASH_BUDGET (1000).
//
// Warning: a falling knife also has a very negative z-score. Keep the
// watchlist to businesses you would happily hold.

import { FundClash, PriceHistory, banner, envFloat, envInt, parseArgs, sharesForBudget, symbolsFrom } from './fundclash-client.mjs';

const SAMPLE = {
  SPY: [...Array.from({ length: 29 }, (_, i) => 500 + (i % 7)), 478],
  QQQ: Array.from({ length: 30 }, (_, i) => 430 + i * 0.5),
  AAPL: Array.from({ length: 30 }, (_, i) => 220 + (i % 4)),
  MSFT: Array.from({ length: 30 }, (_, i) => 420 + (i % 6) * 0.8),
  JPM: Array.from({ length: 30 }, (_, i) => 200 + i * 0.4),
  XOM: Array.from({ length: 30 }, (_, i) => 115 + (i % 5) * 0.6),
};

function zScore(series, window) {
  if (series.length < window) return null;
  const recent = series.slice(-window);
  const mean = recent.reduce((a, b) => a + b, 0) / window;
  const deviation = Math.sqrt(recent.reduce((a, b) => a + (b - mean) ** 2, 0) / window);
  return deviation === 0 ? null : (series.at(-1) - mean) / deviation;
}

const args = parseArgs();
banner('Mean-reversion (pullback) bot', args.live);
const client = new FundClash(args.live);
const history = new PriceHistory(SAMPLE);
const window = envInt('PULLBACK_WINDOW', 20);
const threshold = envFloat('PULLBACK_Z', -1.5);
const discount = envFloat('PULLBACK_LIMIT_DISCOUNT', 0.01);
const budget = envFloat('FUNDCLASH_BUDGET', 1000);

let bought = false;
for (const symbol of symbolsFrom(args, Object.keys(SAMPLE))) {
  const series = await history.series(client, symbol);
  const z = zScore(series, window);
  if (z === null) {
    console.log(`${symbol}: only ${series.length} samples, need ${window} — collecting history`);
    continue;
  }
  console.log(`${symbol}: z-score ${z.toFixed(2)} vs ${window}-sample average, last ${series.at(-1).toFixed(2)}`);
  if (z > threshold) continue;
  const limitPrice = Math.round(series.at(-1) * (1 - discount) * 100) / 100;
  const quantity = sharesForBudget(budget, limitPrice);
  if (quantity < 1) { console.log(`${symbol}: budget buys less than one share — skipping`); continue; }
  bought = true;
  await client.placeOrder({
    symbol, side: 'buy', quantity, orderType: 'limit', limitPrice, timeInForce: 'gtc',
    reason: `Pullback: z-score ${z.toFixed(2)} vs ${window}-sample mean; limit ${(discount * 100).toFixed(0)}% under last.`,
  });
}
if (!bought) console.log(`Nothing is ${Math.abs(threshold).toFixed(1)} standard deviations cheap today. No orders.`);
