# Privacy policy: lending-allocation-backtest

Last updated: 2026-12-22

## Summary

This plugin sends nothing to its author. It has no server of its own, no account, no analytics and no telemetry.

## What the plugin handles

- **Rate history you give it,** as a CSV of public market data. The backtest reads it and prints a report.
- **Pool ids, if you ask it to download history.** The fetch helper sends one request per pool to DefiLlama's public yields API at `yields.llama.fi`. Each request contains a pool id and nothing else.

## What leaves your computer

- **To the author:** nothing.
- **To DefiLlama:** one public `GET /chart/<pool-id>` request per pool you name, and only when you run the fetch helper. DefiLlama sees the request under its own privacy policy.
- The backtest itself works offline.

Your conversation with Claude is handled by Anthropic under Anthropic's own privacy policy. This plugin doesn't change that.

## Storage and retention

The plugin stores nothing by itself. It writes only the files you ask for: the downloaded CSV (`--out`) and, optionally, a result file (`--json`). Both stay on your computer.

## Changes

If the plugin ever handles data differently, this file will be updated in the same release.

## Contact

Open an issue at https://github.com/chrisamz/crypto-skills/issues
