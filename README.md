# Telegram Moderation Bot

A complete, paid SaaS moderation bot for Telegram groups: captcha, raid protection,
banned-word filters, warning escalation, premium features (welcome system, broadcasts,
scheduled messages, analytics, VIP, reputation, night mode, lockdown alerts), a
referral system that grants lifetime free access, and three payment rails —
Telegram Stars, Stripe, and crypto via NOWPayments.

## Quick start (local)

```bash
git clone <this repo>
cd project
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# fill in BOT_TOKEN at minimum
python main.py
```

If you leave `WEBHOOK_URL` blank, the bot runs in long-polling mode (great for
local testing). Set `WEBHOOK_URL` to your public HTTPS URL and the bot will
register a webhook on startup automatically.

## Required environment variables

| Variable | Purpose |
|----------|---------|
| `BOT_TOKEN` | Telegram bot token from [@BotFather](https://t.me/BotFather) |
| `WEBHOOK_URL` | Public HTTPS URL where this bot is reachable (Railway gives you one) |
| `PORT` | Port the HTTP server binds to (Railway injects this) |
| `STRIPE_SECRET_KEY` | From the Stripe dashboard → Developers → API keys |
| `STRIPE_WEBHOOK_SECRET` | From the Stripe dashboard → Developers → Webhooks |
| `NOWPAYMENTS_API_KEY` | From your NOWPayments account → Settings → API keys |
| `NOWPAYMENTS_IPN_SECRET` | From NOWPayments → Settings → IPN |
| `GROUP_PRICE_USD` | One-time activation price per group (default `10`) |
| `TRIAL_DAYS` | Free-trial length in days (default `7`) |

## Deploy to Railway in one click

1. Push this repo to GitHub.
2. New Project → Deploy from GitHub repo → choose this repo.
3. In **Variables**, paste your `.env`. Set `WEBHOOK_URL` to the public domain
   Railway assigned (e.g. `https://your-app.up.railway.app`).
4. Deploy. The bot will set its own Telegram webhook automatically on startup.

The `Procfile` and `railway.json` are already configured. Health checks hit
`/health`.

## Wiring up the payment webhooks

- **Stripe** – point a webhook at `${WEBHOOK_URL}/stripe_webhook` listening for
  `checkout.session.completed`.
- **NOWPayments** – set the IPN callback URL to `${WEBHOOK_URL}/nowpayments_ipn`.
- **Telegram Stars** – no setup required; handled by `pre_checkout_query` /
  `successful_payment` updates.

## Commands cheat sheet

```
/start                       – DM the bot for help; tracks referral deep links
/setup                       – Initial group setup wizard (admin)
/setlog                      – Reply-to-forwarded-message to set log channel
/pay                         – Trigger payment flow
/referral                    – Show referral link & count

/addword <word>              – Add to banned word list
/removeword <word>           – Remove from banned word list
/warnings @user              – Show warning count
/resetwarnings @user         – Reset warnings
/score @user                 – Show member score & reputation
/stats                       – Group stats overview
/analytics                   – Full 7-day health report

/setwelcome <msg>            – Set welcome ({name},{group},{members} vars)
/setrules <text>             – Rules DM'd to new joiners

/autopurge 1h|24h|7d|off     – Auto-delete messages timer
/broadcast <msg>             – DM every member (1/day)
/schedule YYYY-MM-DD HH:MM <msg> – Schedule a post (UTC)
/schedules                   – List pending
/cancelschedule <id>         – Cancel

/blockforwards on|off        – Block forwards from non-whitelisted channels
/whitelistchannel <id>       – Whitelist a channel

/vip / /unvip @user          – Toggle VIP (bypasses moderation)
/nightmode HH:MM HH:MM       – Set night-mode window (or 'off')
/setaccountage <days>        – Min Telegram account age to chat
/requirephone on|off         – Require phone verification

/rep @user                   – Give +1 rep (once per 24h)
/repthreshold <n>            – Auto-VIP at this rep
/repleaderboard              – Top 10 members

/unlock                      – Lift lockdown manually
```

## Architecture

```
project/
├── main.py            entry point – wires handlers, jobs, HTTP routes
├── config.py          env loading
├── database.py        async SQLite layer
├── handlers/
│   ├── moderation.py  captcha, raid, links, banned words, forwards, verification
│   ├── premium.py     welcome, broadcast, scheduler, night mode, VIP, alerts
│   ├── analytics.py   /analytics report
│   ├── commands.py    every admin slash command
│   ├── referrals.py   referral tracking and lifetime-free reward
│   └── payments.py    Stars, Stripe, NOWPayments
├── requirements.txt
├── Procfile
├── railway.json
└── .env.example
```

The bot uses a single aiohttp web server (started inside `main.amain`) that
handles `/telegram`, `/stripe_webhook`, `/nowpayments_ipn`, and `/health`.

## Notes & limitations

- `min_account_age_days` is approximated from the numeric Telegram user id —
  Telegram does not expose creation dates. Treat it as a soft heuristic.
- `require_phone` toggles a flag; Telegram's bot API does not expose whether a
  user has verified a phone number, so admins can use this as policy text only.
- The retroactive auto-purge clears local message stats; Telegram does not let
  bots enumerate every message a user has sent, so non-tracked history can't be
  deleted via API.
- Crypto invoices default to USDT-TRC20 — change the `pay_currency` value in
  `handlers/payments.py::_create_crypto_invoice` to support other coins.
