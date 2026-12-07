# Mizan

A Telegram-based AI health and weight-loss coach. See [docs/FEATURE_SPEC.md](docs/FEATURE_SPEC.md) for what it does and [docs/MASTER_PROMPT.md](docs/MASTER_PROMPT.md) for how it is built.

## Quick start

Requires [uv](https://docs.astral.sh/uv/) and `make`.

```sh
make install   # installs Python 3.12 + dependencies
make check     # format check, lint, type check, tests
make dev       # runs the app at http://127.0.0.1:8000 (try /health)
```

Configuration: copy `env.example` to `.env` and fill it in. `.env` is never committed.
