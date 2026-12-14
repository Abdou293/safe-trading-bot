# Security checklist

Checked on 2026-12-14, before the first push.

| Check | How it is verified | Result |
|---|---|---|
| `.env` never tracked, now or in history | `scripts/secret_scan.sh`, step 1 | Pass |
| No secrets in the working folder | gitleaks, step 2 | Pass |
| No secrets in the Git history | gitleaks, step 3 | Pass |
| `.env.example` holds placeholders only | `test_project_hygiene.py` | Pass |
| Live execution refused | `test_execution.py` | Pass |
| Only testnet addresses accepted | `test_execution.py` | Pass |
| No withdrawal or transfer code | `test_execution.py` source scan | Pass |
| Keys with wallet permissions refused | `test_execution.py`, fake client | Pass |
| Signals not sent twice after restart | `test_service.py` | Pass |
| Kill switch | `test_service.py`, `test_execution.py` | Pass |
| Commands only from the configured chat | `test_telegram.py` | Pass |
| Dashboard and API bind to 127.0.0.1 | `app/cli.py` | Pass |
| Public demo is read-only | `test_dashboard.py` | Pass |
| Personal material ignored (`private/`) | `.gitignore`, `test_project_hygiene.py` | Pass |
| Tests on Python 3.11, 3.12, 3.13 and the history scan in CI | `.github/workflows/ci.yml`, run on the first push | Pass |

## Not verified

- Telegram with a real bot.
- The testnet adapter against the real testnet.
- Public hosting of the demo.
