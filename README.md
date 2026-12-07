# Mizan

A Telegram-based AI health and weight-loss coach. See [docs/FEATURE_SPEC.md](docs/FEATURE_SPEC.md) for what it does and [docs/MASTER_PROMPT.md](docs/MASTER_PROMPT.md) for how it is built.

## Quick start

Requires [uv](https://docs.astral.sh/uv/), `make` and Docker.

```sh
make install   # installs Python 3.12 + dependencies
make check     # starts local Postgres; format check, lint, type check, tests
make migrate   # creates the tables in DATABASE_URL
make bot       # runs the Telegram bot on your computer
```

Configuration: copy `env.example` to `.env` and fill it in. `.env` is never committed.
