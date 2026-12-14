# Optional execution: paper and testnet

Execution is **off by default**. When switched on, signals that passed the risk rules of one
account are also placed as orders, either simulated or on an exchange testnet.

**There is no live mode.** A configuration that asks for `live` (or any other unknown mode)
is rejected at start-up, and there is no code for withdrawals or transfers.

## Switching it on

```yaml
execution:
  mode: paper          # off (default) | paper | testnet
  account: eval-10k    # whose risk decision and position size are followed
  slippage_bps: 5      # paper only
```

Then run `uv run python -m tradingbot.app.cli signals` as usual.

| Mode | Where orders go | Keys | Money |
|---|---|---|---|
| `off` | nowhere | none | none |
| `paper` | simulated from public 1-minute candles | none | none |
| `testnet` | Bybit USDT perpetual **testnet** | testnet only | fake |

## Testnet setup

1. Create an account on the Bybit **testnet** site and an API key that can trade derivatives
   and has **no wallet permission** (no transfer, no withdrawal).
2. Put it in `.env`, which is git-ignored:
   `EXCHANGE_TESTNET_API_KEY=` and `EXCHANGE_TESTNET_API_SECRET=`.
3. Use one-way position mode on the testnet account.

Before anything is sent, the program checks that every address of the exchange client is a
known testnet host, and refuses a key with wallet permissions.

Testnet prices differ from the real market, sometimes widely, while signals come from public
market data. A testnet run shows that orders are handled correctly. It says **nothing about
a strategy's performance**.

## How orders are handled

- **Entry:** one market order. Its size is the account's planned size, rounded down to the
  venue's quantity step; below the venue minimum nothing is sent.
- **Protection:** a filled entry immediately gets a stop for the whole position and
  reduce-only limit orders for the targets. If the stop is refused or disappears, the
  position is closed at market and an alert is sent.
- **One position per symbol:** a second signal on a busy symbol is journalled, not executed.
- **Freshness:** a signal is entered only shortly after its candle closed. Old signals found
  after a restart are never entered.
- **No duplicates:** each order is stored before it is sent, with a client ID derived from
  the signal. After a crash the venue is asked for that ID. An entry that cannot be found is
  not sent again; check the venue.
- **Kill switch:** stops new entries at once and cancels entries still waiting. Protective
  orders stay, so open positions keep their stop. Pause stops new entries.
- **Results:** shown in the journal and dashboard as `execution_source`, `execution_state`
  and `execution_pnl` (closed positions, after estimated fees; funding is not included).
  They never change the risk ledger, which follows only your own reports.

## Limitations

- **The testnet adapter has only been tested against fakes.** It must be tried with real
  testnet keys before being relied on.
- Paper fills assume the whole order fills at once; there is no order book or partial fill.
- A stop and target inside the same minute count as a stop.
- With several accounts, only the one named in `execution.account` is followed.
