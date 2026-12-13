#!/usr/bin/env node
// Dividend / value bot — equal-weight a basket of dividend payers.
//
// Idea: the boring strategy that beats most exciting ones. Hold a fixed
// basket of established dividend payers, put the same paper dollars into
// each, and top up whichever leg has drifted smallest. No forecasts, no
// timing — diversification, yield, and rebalancing discipline.
//
// Try it (30 seconds, sends nothing):
//     node dividend-value-bot.mjs
//
// Trade for real (paper):
//     FUNDCLASH_API_KEY=fc_… node dividend-value-bot.mjs --live
//
// Tune: FUNDCLASH_SYMBOLS (default SCHD,VYM,JNJ,PG,KO,PEP),
// FUNDCLASH_BUDGET (1000/leg), DIVIDEND_MAX_LEGS (2 per run).
// Live mode reads portfolio balances first and tops up the legs you hold
// least of. Check each name's current yield yourself — a high yield can
// be a warning, not a gift.

import { FundClash, PriceHistory, banner, envFloat, envInt, parseArgs, sharesForBudget, symbolsFrom } from './fundclash-client.mjs';

const SAMPLE = { SCHD: Array(30).fill(27), VYM: Array(30).fill(118), JNJ: Array(30).fill(152),
                 PG: Array(30).fill(168), KO: Array(30).fill(62), PEP: Array(30).fill(145) };

const args = parseArgs();
banner('Dividend / value bot', args.live);
const client = new FundClash(args.live);
const history = new PriceHistory(SAMPLE);
const budget = envFloat('FUNDCLASH_BUDGET', 1000);
const maxLegs = envInt('DIVIDEND_MAX_LEGS', 2);
const basket = symbolsFrom(args, Object.keys(SAMPLE));

const held = {};
if (client.live) {
  const balances = await client.portfolioBalances();
  for (const position of balances.positions ?? balances.holdings ?? []) {
    if (position.symbol) held[String(position.symbol).toUpperCase()] = Number(position.quantity ?? position.shares ?? 0);
  }
}

const legs = [...basket].sort((a, b) => (held[a] ?? 0) - (held[b] ?? 0)).slice(0, maxLegs);
for (const symbol of legs) {
  const price = (await history.series(client, symbol)).at(-1);
  const quantity = sharesForBudget(budget, price);
  console.log(`${symbol}: last ${price.toFixed(2)}, currently holding ${held[symbol] ?? 0} shares`);
  if (quantity < 1) { console.log(`${symbol}: budget buys less than one share — raise FUNDCLASH_BUDGET`); continue; }
  await client.placeOrder({
    symbol, side: 'buy', quantity,
    reason: 'Dividend basket: equal-weight top-up of the smallest leg.',
  });
}
