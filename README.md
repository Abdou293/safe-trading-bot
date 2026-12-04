# Safe Trading Bot Framework

A signal-first trading framework: run strategies, receive clear signals, place trades
yourself, keep a journal and stay inside prop-firm style risk limits.

**Status:** early development (project setup). Features described in `docs/` are being
built in phases.

## Disclaimer

This project is a software engineering and risk control showcase. It is **not financial
advice** and makes **no promise of profit**. Past performance does not predict future
results. Trading can lose money. Real-money execution is out of scope.

## Development setup (Linux / WSL2)

Requires [uv](https://docs.astral.sh/uv/) and [gitleaks](https://github.com/gitleaks/gitleaks).

```bash
uv sync
uv run pre-commit install
uv run pytest
```

Before every push, the whole folder and Git history are scanned for secrets:

```bash
./scripts/secret_scan.sh
```

## License

MIT, see [LICENSE](LICENSE).
