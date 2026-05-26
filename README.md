# 🛡️ Varek — the iron guardian for Telegram groups

Varek is a complete, production-ready Telegram moderation bot. It stands at
the door of your group like a mechanical enforcer: blocking spam, verifying
joiners, sharing bans across federated groups, and giving admins the tools to
run a clean, friendly community — all in one bot, on one subscription.

| Tier     | Price        | Access                                                                            |
|----------|--------------|-----------------------------------------------------------------------------------|
| Free     | $0 forever   | Captcha, banned words, CAS, auto kick/mute/ban, raid protection, mod-log          |
| Starter  | $4.99 / mo   | Core moderation + welcome system + analytics + audit mode + verification + VIP    |
| Pro      | $9.99 / mo   | Everything: federation, broadcast, scheduler, fun features, giveaways, reputation |
| Lifetime | $49 one-time | Full Pro access, forever                                                          |

Every new group gets a **7-day Pro trial** automatically — no card required.

---

## What's inside

```
.
├── main.py                # entry point — wires handlers, jobs, webhook server
├── config.py              # env loading, tier definitions, feature gating
├── database.py            # async SQLite (Postgres-ready) data layer
├── i18n.py                # locales loader + t() helper
├── requirements.txt
├── Procfile
├── railway.json
├── .env.example
├── locales/               # one JSON per supported language
│   ├── en.json   es.json   pt.json   ar.json
│   ├── ru.json   ja.json   id.json
├── data/
│   └── trivia.json        # 50+ trivia questions, 5 categories
└── handlers/
    ├── moderation.py      # captcha, CAS, raid, banned words, links, verification
    ├── payments.py        # Stripe, Telegram Stars, NOWPayments crypto
    ├── commands.py        # every admin & member slash command
    ├── referrals.py       # referral tracking, 20% commission, lifetime trigger
    ├── federation.py      # create, link, ban-sync across groups
    ├── premium.py         # welcome, broadcast, scheduler, night mode, VIP, alerts
    ├── fun.py             # daily, badges, trivia, polls, word of day, giveaway
    ├── analytics.py       # /analytics report
    ├── audit.py           # audit-mode dry-run logging
    └── ui.py              # inline keyboards, menus, footer-aware send helpers
```

---

## Zero-coding-experience deployment guide

You will be done in roughly **20 minutes**. Follow each step exactly.

### 1) Create your bot on Telegram

1. Open Telegram and message [@BotFather](https://t.me/BotFather).
2. Send `/newbot`. Pick a display name (e.g. `Varek Guardian`) and a username
   ending in `bot` (e.g. `MyVarekBot`).
3. BotFather replies with a token like `123456789:ABC...`. **Copy it** — this
   is your `BOT_TOKEN`.
4. While in BotFather, send `/setprivacy` → pick your bot → choose **Disable**.
   This lets Varek see every message in the group (needed for filtering).
5. Send `/setjoingroups` → pick your bot → choose **Enable**.

### 2) Get your Telegram user id

1. Message [@userinfobot](https://t.me/userinfobot) on Telegram.
2. It will reply with your numeric id (e.g. `123456789`). **Copy it** — this
   is your `OWNER_ID`.

### 3) (Optional) Stripe — accept cards & Apple Pay

1. Sign up at [stripe.com](https://stripe.com).
2. Open the dashboard, switch to **Developers → API keys**, copy your secret
   key (`sk_live_...` or `sk_test_...`). That's `STRIPE_SECRET_KEY`.
3. Once you have Varek deployed and know its public URL, go to **Developers →
   Webhooks → Add endpoint**. Endpoint URL: `https://YOUR_DOMAIN/stripe_webhook`.
   Listen for `checkout.session.completed`, `invoice.paid`, and
   `customer.subscription.deleted`. Copy the signing secret (`whsec_...`).
   That's `STRIPE_WEBHOOK_SECRET`.

### 4) (Optional) NOWPayments — accept crypto

1. Sign up at [nowpayments.io](https://nowpayments.io).
2. Settings → **API keys** → generate one. That's `NOWPAYMENTS_API_KEY`.
3. Settings → **IPN** → set the callback URL to
   `https://YOUR_DOMAIN/nowpayments_ipn` and copy the IPN secret — that's
   `NOWPAYMENTS_IPN_SECRET`.

### 5) Deploy to Railway (recommended one-click cloud)

1. Push this repo to GitHub.
2. Go to [railway.app](https://railway.app) → **New Project** → **Deploy from
   GitHub repo** → choose this repo.
3. Open the project → **Variables** tab → paste your `.env` values. At
   minimum, set:
   - `BOT_TOKEN`
   - `BOT_USERNAME` (your bot's @username, no @)
   - `OWNER_ID`
4. Railway gives you a public URL like `https://yourapp.up.railway.app`. Copy
   it. Paste it into the `WEBHOOK_URL` variable.
5. Trigger a re-deploy. Done — Varek registers its own Telegram webhook on
   startup. Health check is `/health`.

### 6) Local development

```bash
git clone <this repo>
cd varek
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# put BOT_TOKEN in .env, leave WEBHOOK_URL empty
python main.py
```

With no `WEBHOOK_URL` the bot uses long polling — perfect for testing.

### 7) Add Varek to your group

1. In Telegram, open your group → **Manage group → Administrators → Add
   admin** → choose your Varek bot.
2. Tick the permissions: delete messages, ban users, pin messages, restrict
   members. (Varek won't work properly without these.)
3. In the group, type `/setup`. That's it — your 7-day Pro trial is active.
4. Configure: `/setwelcome`, `/setrules`, `/addword`, `/setlang`,
   `/nightmode`, etc.

---

## Bot directory submissions

Get more groups using Varek by submitting it to these directories (open each
link in your browser):

- TopTelegramBots — https://toptelegrambots.com/submit
- BestOfTelegram — https://bestoftelegram.com/submit
- FindMini — https://findmini.app/submit
- Botostore — https://botostore.com/add-bot
- TGDIR — https://tgdir.com/add
- GramBots — https://grambots.com/submit
- Telemetrio — https://telemetr.io/en/bots/add

(If a directory URL changes, search Google for `"<directory name>" submit bot`.)

---

## Full command reference

### All tiers
```
/start                       Welcome + main menu
/setup                       Initial group setup wizard
/upgrade                     Pick a paid tier
/myplan                      Current tier, expiry, referral stats
/referral                    Referral link & dashboard
/redeem <code>               Redeem a promo code
/sharebot                    Post a promo line to the group
/setlang <code>              en, es, pt, ar, ru, ja, id
/cas on|off                  Toggle Combot Anti-Spam integration
/addword <word>              Add a banned word
/removeword <word>           Remove a banned word
/warnings @user              Show warnings
/resetwarnings @user         Reset warnings
/score [@user]               Score, rep, badges
/stats                       7-day moderation summary
```

### Starter+
```
/audit on|off                Toggle audit mode
/auditreport                 Last 24h dry-run summary
/setwelcome <msg>            Use {name}, {group}, {members}
/setwelcome_autodelete on|off
/setrules <text>             DM'd to new members
/setaccountage <days>
/requirephone on|off
/blockforwards on|off
/whitelistchannel <id>
/nightmode HH:MM HH:MM       (UTC) or 'off'
/vip @user      /unvip @user
/analytics                   7-day health report
```

### Pro
```
/autopurge 1h|24h|7d|off
/broadcast <msg>             1/24h cooldown
/schedule YYYY-MM-DD HH:MM <msg>
/schedules        /cancelschedule <id>
/rep @user        (members can use)
/repthreshold <n>
/repleaderboard
/unlock                      Lifts lockdown
/fedinvite <name>
/fedlink <token>
/fedfedban @user <reason>
/fedunban @user
/fedbans          /fedinfo
/trivia                      10-minute cooldown
/poll Question | A | B | C
/closepoll
/wordofday HH:MM             or 'off'
/giveaway <prize> <hours>
/daily                       (members) +1..+10 rep, 24h cooldown
/8ball <question>            (members)
/vibe                        (members)
```

### Owner only
```
/gencode <discount%|lifetime> <uses> <YYYY-MM-DD>
```

---

## Payment endpoints (already wired)

- Telegram Stars — handled natively via `PreCheckoutQuery` + `SuccessfulPayment`.
- Stripe — webhook at `POST /stripe_webhook`. Sessions carry only `group_id`
  and `tier` in metadata; **no personal data is stored**.
- NOWPayments — IPN at `POST /nowpayments_ipn`. 10% discount applied
  automatically for crypto orders.

---

## Localization

All bot strings live in `locales/<lang>.json`. To add a new language, copy
`locales/en.json`, translate every value, save as `<code>.json`, then append
the code to `SUPPORTED_LANGUAGES` in `config.py`. Missing keys fall back to
English so nothing ever breaks.

---

## Notes & limitations

- CAS lookups use the free public [api.cas.chat](https://api.cas.chat)
  endpoint. If their API is down, Varek silently skips that check and relies
  on captcha + filters.
- `min_account_age_days` is approximated from the Telegram numeric id —
  Telegram does not expose creation dates. Treat it as a soft heuristic.
- `require_phone` is policy text; the Bot API does not expose whether a user
  verified a phone number.
- Retroactive auto-purge only clears tracked stats; Telegram's API doesn't
  let bots enumerate every past message by author.
- Federation bans sync within seconds; users banned at the federation level
  are also re-banned the moment they try to rejoin any federated group.

---

⚡ Powered by Varek — built to stand the watch.
