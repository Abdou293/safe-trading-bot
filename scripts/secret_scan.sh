#!/usr/bin/env bash
# Full secret scan: working folder and entire Git history. Run before every push.
set -euo pipefail

cd "$(git rev-parse --show-toplevel)"

if ! command -v gitleaks >/dev/null 2>&1; then
    echo "ERROR: gitleaks is not installed or not on PATH." >&2
    exit 1
fi

echo "[1/3] Checking that no .env file is tracked or present in history"
tracked=$( { git ls-files; git log --all --pretty=format: --name-only; } |
    grep -E '(^|/)\.env($|\.)' | grep -vE '\.env\.example$' | sort -u || true)
if [[ -n "$tracked" ]]; then
    echo "ERROR: environment files found in the index or history:" >&2
    echo "$tracked" >&2
    exit 1
fi
echo "OK"

echo "[2/3] Scanning the working folder"
gitleaks dir . --config scripts/gitleaks-dir.toml --redact --verbose --no-banner

echo "[3/3] Scanning the whole Git history"
gitleaks git . --redact --verbose --no-banner

echo "Secret scan passed."
