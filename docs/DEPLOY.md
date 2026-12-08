# Deploying Mizan to Railway

One Railway service runs everything: the web app, the Telegram webhook and the minute scheduler. Railway builds it from the `Dockerfile` at the repo root, which it detects without any settings.

## One-time setup

1. Install the Railway CLI, then run `railway login`.
2. In the repo folder, run `railway link` and pick (or create) the project and service.
3. In the Railway dashboard, open the service's **Settings**:
   - **Healthcheck path:** `/health`.
   - **Replicas:** 1. This one matters: with 2 replicas, every check-in would go out twice.
   - **Networking:** generate a public domain, for example `https://mizan-xyz.up.railway.app`.
4. In the service's **Variables**, set these. Names are in `env.example`:

   | Variable | Value |
   | --- | --- |
   | `APP_ENV` | `prod` |
   | `LOG_FORMAT` | `json` |
   | `TELEGRAM_MODE` | `webhook` |
   | `PUBLIC_BASE_URL` | the domain from step 3 |
   | `TELEGRAM_WEBHOOK_SECRET` | a long random string (letters, digits, `_` and `-` only) |
   | `CHART_LINK_SECRET` | another long random string |
   | `APP_DATABASE_URL` | the Supabase session-pooler URL for `mizan_app` |
   | `TELEGRAM_BOT_TOKEN`, `OWNER_TELEGRAM_ID` | as in your `.env` |
   | `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `USDA_API_KEY` | as in your `.env` |
   | `SUPABASE_URL`, `SUPABASE_SERVICE_KEY` | as in your `.env` |

   `DATABASE_URL` (the admin URL) is **not** needed on Railway. Migrations run from your computer with `make migrate`.

## Every deploy

1. Run `make check`. Everything must be green.
2. If there's a new migration, run `make migrate` from your computer.
3. Run `make deploy`. This runs `railway up --detach`.

When the service starts, it registers the webhook with Telegram itself, using `PUBLIC_BASE_URL` and the secret. Stop any local `make bot` first: Telegram allows either polling or a webhook, not both.

## Check it

- `GET https://<domain>/health` returns `{"status": "ok", ...}`.
- Send the bot a message in Telegram.
- In the Railway logs, look for `telegram_webhook_ready` and `bot_started`.

## Note on Railway config files

Railway's `railway.json` ("Config as Code") is deprecated and stops working on 2027-01-01. Its replacement, "Infrastructure as Code", needs an npm package. Until the owner decides on that, the few settings Mizan needs are set once in the dashboard (step 3).
