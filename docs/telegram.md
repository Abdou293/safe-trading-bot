# Telegram delivery and control

## Setup

1. In Telegram, open **@BotFather**, send `/newbot` and follow the questions.
2. Copy `.env.example` to `.env` and put the token after `TELEGRAM_BOT_TOKEN=`. Keep it
   there: `.env` is ignored by Git. Never paste it into chats, issues or screenshots.
3. Send any message to your new bot, then find your chat ID:

   ```bash
   uv run python -m tradingbot.app.cli telegram-chats
   ```

4. Add the number after `TELEGRAM_CHAT_ID=` in `.env`, then check delivery:

   ```bash
   uv run python -m tradingbot.app.cli telegram-test
   ```

5. Start signals with Telegram:

   ```bash
   uv run python -m tradingbot.app.cli signals --telegram
   ```

The bot uses long polling, so no public address or open port is needed. It runs only while
the process runs.

## Commands

| Command | Effect |
|---|---|
| `/status` | Switches, data age, queued messages, strategies and changed settings |
| `/signals` | Latest signals and what the market did |
| `/risk` | Equity, limits, locks and payout progress per account |
| `/journal [n]` | Latest journal rows |
| `/fill <id> <qty> <price> [account]` | Report an entry |
| `/exit <id> <price> [qty] [fee] [account]` | Report an exit; quantity defaults to all that is open, fee (both sides) to an estimate |
| `/skip <id> [account]` | You did not take it. The **Skip** button under a signal does this for every account without a report |
| `/note <id> <text>` | Attach a note |
| a photo captioned `<id> [note]` | Stored as a screenshot on this machine |
| `/toggle <strategy> <on\|off> [symbol]` | Takes effect at once |
| `/set <strategy> <param> <value> [symbol]` | Validated, stored, and the engine restarts with it. Lists are written `1,2` |
| `/pause`, `/resume` | Hold back new signals; follow-ups continue |
| `/kill` | Stop signals and follow-ups, at once |

`<id>` may be its first four characters if no other signal starts the same way. `[account]`
can be left out when only one account is configured.

Changes made with `/toggle` and `/set` are stored in the database, survive restarts and win
over the configuration file; `/status` lists them. Candles that close while the engine
restarts are journalled as `late`.

## Security

- Only the private chat in `TELEGRAM_CHAT_ID` is obeyed. Everything else gets no reply and
  is noted in the journal.
- The kill switch and an account reset can only be undone on the host:
  `control unkill`, `control reset-account --account <name>`. Someone holding your Telegram
  account or bot token therefore cannot lift them.
- Anyone with the token can read what is sent to the bot and send messages as it. If it
  leaks, revoke it with `/revoke` in @BotFather.
- Tokens are removed from the log file (`logs/tradingbot.log`).

## Delivery

Messages follow the rules in [signals and risk](signals-and-risk.md): rate limits and
failed connections are retried; an unanswered request may have arrived, so it is never
resent and you are alerted; a message Telegram refuses is dropped with an alert.

## Journal export

```bash
uv run python -m tradingbot.app.cli journal --out reports/journal.csv
```

One row per account and signal, plus one per idea that was blocked or suppressed, with the
reason. `pnl` and `r_multiple` come only from your reports; `assumed_pnl` is a market stop
you have not reported.
