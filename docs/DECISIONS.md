# Decision log

Each entry records a decision approved by the project lead and the trade-off accepted.

## 2026-12-05 - Project baseline

Options and trade-offs were proposed, then approved by the project lead.

| # | Decision | Trade-off accepted |
|---|---|---|
| 1 | Develop inside the WSL2 filesystem | Less convenient from Windows tools, but faster and close to Linux hosting |
| 2 | `uv` with Python 3.12, supporting 3.11+ | Not the newest Python, to avoid library compatibility problems |
| 3 | Streamlit dashboard on top of the service layer; FastAPI for API and health | Less custom UI than a separate frontend, much less complexity |
| 4 | `python-telegram-bot` | - |
| 5 | SQLite through SQLAlchemy 2 with Alembic migrations | More setup than raw SQL, easier move to PostgreSQL |
| 6 | YAML configuration validated by pydantic; Telegram overrides stored in the database | Two configuration layers to document |
| 7 | Binance first, then Bybit, using public USDT perpetual market data | Funding costs must be modelled or stated as a limitation |
| 8 | If delivery of a signal is uncertain after a crash, do not resend; alert the user | A rare signal may be replaced by an alert, in exchange for no duplicates |
| 9 | Private repository until publishing; secret scan before every push | - |
| 10 | Personal portfolio material stays in a git-ignored folder | - |
