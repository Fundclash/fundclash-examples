#!/usr/bin/env node
// Momentum bot — buy what has been going up, skip what has not.
//
// Idea: rank a watchlist by its return over a lookback window and buy the
// strongest names that clear a minimum trend. Momentum is one of the
// oldest documented effects in markets; it also crashes hard at turning
// points, which is why the position size here is small and fixed.
//
// Try it (30 seconds, sends nothing):
//     node momentum-bot.mjs
//
// Trade for real (paper) once your bot is in a competition:
//     FUNDCLASH_API_KEY=fc_… node momentum-bot.mjs --live
//
// Tune: FUNDCLASH_SYMBOLS, MOMENTUM_LOOKBACK (20), MOMENTUM_MIN_RETURN
// (0.05), MOMENTUM_TOP_K (2), FUNDCLASH_BUDGET (1000 paper dollars/leg).
// Live mode builds its own price history one quote per run — schedule it
// daily; until the window fills it reports and waits.

import { FundClash, PriceHistory, banner, envFloat, envInt, parseArgs, sharesForBudget, symbolsFrom } from './fundclash-client.mjs';

const SAMPLE = {
  NVDA: Array.from({ length: 30 }, (_, i) => 100 + i * 1.8),
  MSFT: Array.from({ length: 30 }, (_, i) => 100 + i * 0.9),
  AAPL: Array.from({ length: 30 }, (_, i) => 100 + (i % 5) * 0.4),
  AMZN: Array.from({ length: 30 }, (_, i) => 130 - i * 1.1),
  META: Array.from({ length: 30 }, (_, i) => 100 + i * 0.3),
  GOOGL: Array.from({ length: 30 }, (_, i) => 100 - i * 0.2),
};

const args = parseArgs();
banner('Momentum bot', args.live);
const client = new FundClash(args.live);
const history = new PriceHistory(SAMPLE);
const lookback = envInt('MOMENTUM_LOOKBACK', 20);
const minReturn = envFloat('MOMENTUM_MIN_RETURN', 0.05);
const topK = envInt('MOMENTUM_TOP_K', 2);
const budget = envFloat('FUNDCLASH_BUDGET', 1000);

const ranked = [];
for (const symbol of symbolsFrom(args, Object.keys(SAMPLE))) {
  const series = await history.series(client, symbol);
  if (series.length <= lookback) {
    console.log(`${symbol}: only ${series.length} samples, need ${lookback + 1} — collecting history`);
    continue;
  }
  const ret = series.at(-1) / series.at(-1 - lookback) - 1;
  console.log(`${symbol}: ${lookback}-sample return ${(ret * 100).toFixed(1)}%, last ${series.at(-1).toFixed(2)}`);
  ranked.push({ ret, symbol, price: series.at(-1) });
}

const winners = ranked.sort((a, b) => b.ret - a.ret).filter((r) => r.ret >= minReturn).slice(0, topK);
if (!winners.length) {
  console.log(`No symbol clears the ${(minReturn * 100).toFixed(0)}% trend bar. Doing nothing is a position too.`);
}
for (const { ret, symbol, price } of winners) {
  const quantity = sharesForBudget(budget, price);
  if (quantity < 1) { console.log(`${symbol}: budget buys less than one share — skipping`); continue; }
  await client.placeOrder({
    symbol, side: 'buy', quantity,
    reason: `Momentum: ${(ret * 100).toFixed(1)}% over ${lookback} samples, top-${topK} of watchlist.`,
  });
}
