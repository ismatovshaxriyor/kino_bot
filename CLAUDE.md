# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Overview

Telegram movie bot ("KinoBot") built with `python-telegram-bot` v22 (async). Users browse/search a catalog of movies by name, genre, year, and rating, watch them inline, rate them, and get AI recommendations. Admins/managers manage the catalog (movies, genres, countries, channels, managers), broadcast messages, and view statistics. The UI language is Uzbek; code comments are mostly Uzbek.

## Running

The system runs as **two separate processes** that communicate over a Redis queue:

```bash
python main.py     # the bot: polls Telegram, handles updates, enqueues outbound messages
python worker.py   # the worker: drains the Redis queue and actually sends messages to Telegram
```

Both must run for the bot to deliver any outbound message (see Architecture). Start infrastructure first:

```bash
docker-compose up -d        # Redis (localhost:6379) + Postgres
```

Dependencies: `pip install -r requirements.txt` (includes `APScheduler` for the JobQueue). The `.env` is loaded by `utils/settings.py`, which **validates required vars at import** (via `_require`/`_require_int`) and raises `ConfigError` with a clear message if any are missing:
- **Required** (bot won't start without them): `BOT_TOKEN`, `ADMIN_ID`, `MANAGER_ID`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`.
- **Optional** (read with `os.environ.get`, so a missing value is silently fine): `GEMINI_API_KEY` (AI features no-op without it), `GEMINI_MODEL` (default `gemini-2.5-flash`), `REDIS_URL` (default `redis://localhost`), `INLINE_THUMB_URL`, `PG_DUMP_PATH`, `DB_DOCKER_CONTAINER` (latter two affect backup format — see backup notes).

There is no test suite or linter configured.

## Deployment (Docker / EC2)

Production runs **fully in Docker** — see `docs/DEPLOY_EC2.md` for the step-by-step EC2 guide. `docker-compose.yml` defines four services: `redis`, `db` (`postgres:15-alpine`), and `bot`/`worker` (both built from the root `Dockerfile`, gated behind the `app` compose **profile** so a bare `docker compose up -d` still starts infra-only for local dev, where you run `python main.py`/`worker.py` on the host). Key points:
- Compose injects `DB_HOST=db`, `DB_PORT=5432`, `REDIS_URL=redis://redis` into the bot/worker containers, **overriding** `.env` (which still supplies all secrets via `env_file`). Postgres/Redis ports are bound to `127.0.0.1` only.
- The image installs `postgresql-client-15` (version-matched to the server) so `pg_dump` backups work over the compose network — no `DB_DOCKER_CONTAINER` needed in Docker.
- `migrations/` is **gitignored**, so a fresh deploy has no migration history: create the schema with `docker compose run --rm bot aerich init-db`, or restore a `.sql.gz` backup (which carries the schema). `./migrations` is mounted as a volume so server-generated migrations persist.
- `Makefile` wraps the common ops (`make up`, `make logs`, `make init-db`, `make deploy`, `make backup`, …).

## Database migrations (aerich + Tortoise ORM)

`pyproject.toml` points aerich at `database.TORTOISE_ORM` with migrations in `./migrations`.

```bash
aerich migrate --name <desc>   # generate a migration after changing models
aerich upgrade                 # apply migrations
```

DB connects via `psycopg://` (Postgres). `init_db.py` builds `TORTOISE_ORM` from `DATABASE_URL` and `post_init()` runs `Tortoise.init`, creates the `pg_trgm` GIN index on `movie_name` (idempotent `ensure_search_index()`, which speeds up the `icontains` searches and degrades gracefully without the privilege), and registers bot commands on startup.

## Architecture

### Redis send-queue / worker indirection (most important to understand)

`utils/redis_manager.py` **monkey-patches** `Bot`/`ExtBot` methods (`send_message`, `send_video`, `edit_message_text`, `edit_message_caption`, `edit_message_reply_markup`, `delete_message`). `apply_redis_patch()` is called at the top of `main.py` *before* the Application is built.

Consequences when working in handlers/callbacks:
- Calling `await update.message.reply_text(...)`, `context.bot.send_message(...)`, etc. does **not** send immediately — it serializes the call and `rpush`es it onto the `bot_queue` Redis list. `worker.py` (`run_worker`) `blpop`s and invokes the *original* method. **If the worker isn't running, nothing is delivered.**
- Patched send methods return `None`, not a `Message`. Do not rely on the return value (e.g. to capture `message_id`) for queued sends.
- To bypass the queue and send synchronously (and get a real return value), pass `direct=True` to `send_message`/`send_video`.
- Only JSON-serializable kwargs survive: `clean_kwargs()` drops `DefaultValue` sentinels, converts enums via `.value`, and turns `reply_markup` into a dict. Passing non-trivial objects through these calls will silently drop them.
- The worker centralizes error handling: `BadRequest "message is not modified"` is swallowed; a failed `send_video` sends the user a friendly fallback and notifies `ADMIN_ID`/`MANAGER_ID` with the parsed movie name/code; worker-level exceptions are reported to `ADMIN_ID`. It also paces sends (`SEND_INTERVAL`) and, on `RetryAfter` (flood-limit), sleeps and re-queues the message to the front of the list. `REDIS_URL` comes from settings.

### Handler registration

`main.py` is the single wiring point. All handlers/callbacks/admin modules are star-imported via package `__init__.py` files (`handlers/`, `callbacks/`, `admins/`). Routing patterns:
- Reply-keyboard buttons are matched by emoji `filters.Regex(...)` text, gated by `filters.ChatType.PRIVATE`.
- `CallbackQueryHandler`s are split by `callback_data` prefix (`movie_`, `genre_`, `country_`, `manager_`, `channel_`, `stats_`, and a combined user pattern `ugenre_|uyear_|upage_|umovie_|...`). When adding a new callback button, register its prefix here.
- **User menu** (`utils/user_btns.py`): main reply keyboard is `🍿 Kinolar` + `📺 Seriallar` (blue), `👑 VIP guruh` (green, only when enabled), `🆓 Bepul guruh` (when linked) + `🤖 AI yordamchi`, `👤 Kabinet`; colours use `colored()` (Bot API `style` via `api_kwargs`); sub-menus are `movies_menu_btns` / `cabinet_btns`, handled in `handlers/menu_handler.py`. Reply-button texts are matched by the same regex list as the admin buttons (first match wins), so a user label must never match an admin pattern (e.g. `🎬 Kinolar`, `📊 Statistika`, `🔙 Ortga`) — `tests/test_menu.py` parses `main.py` and checks routing. Old buttons keep working (Telegram caches the old keyboard until `/start`).
- Multi-step flows use `ConversationHandler` (e.g. `add_movie_conf_handler`, `edit_movie_handler`, `broadcast_conv_handler`).

### Directory roles

- `handlers/` — user-facing commands & message handlers (start, search, history, top, inline query, AI assistant, error handler).
- `callbacks/` — inline-button callback query handlers, split by domain.
- `admins/` — admin/manager features: add/edit movie conversations, genres, countries, channels, managers, broadcast, statistics, file checker.
- `database/` — Tortoise models (`Movie`, `Genre`, `Countries`, `Channels`, `User`, `UserMovieHistory`, `Rating`) + `init_db`. Package `__init__` re-exports all models; Tortoise's app config registers models under `"database"`.
- `utils/` — `settings.py` (env/config + validation, `PAGE_SIZE=40`, `MOVIES_PER_PAGE=15`, `REDIS_URL`), `redis_manager.py`, `movie_card.py`, `decorators.py`, `pagination.py`, keyboard builders (`admin_btns`, `user_btns`), `checker.py` (subscription checks), `error_notificator.py`.
- `utils/movie_card.py` — **the single source of truth for rendering a movie**. `build_movie_card(movie, *, user, user_id, bot_username)` returns `(caption_html, reply_markup)` (rating/edit/share/part-nav buttons); `build_parts_list_card(movie, child_parts)` returns the part-picker; `movie_caption`, `get_child_parts`, `is_privileged`. The user-facing movie card was previously copy-pasted across `user_callbacks.py`, `common_handler.py`, and `inline_query_handler.py` — always render via this helper, never re-inline it. `is_privileged()` uses `user.user_type == USER_TYPE.ADMIN` (note: `str(user.user_type) == 'admin'` is broken on Python 3.11+).
- `services/ai_assistant.py` — Gemini (`google-genai`) wrapper with in-memory cache, rate limiting, quota-retry decorator, and DuckDuckGo web-search enrichment. Exposes a module-level singleton `ai_assistant`. **It is synchronous** (`requests`, `time.sleep`, blocking SDK) — callers MUST offload it with `await asyncio.to_thread(...)` (see `handlers/common_handler.py`) or it blocks the whole event loop.
- `admins/backup_handler.py` — DB backup: `create_backup()` tries host `pg_dump` → `pg_dump` inside the Postgres container (if `DB_DOCKER_CONTAINER` is set) → a generic JSON dump of all public tables via raw SQL, in that order (all gzipped). `send_backup()` sends it as a **document** (`send_document` is not Redis-patched, so it bypasses the worker; status messages use `direct=True` to keep ordering). The "💾 Zaxira nusxa" reply button (`backup_handler`, super-admin only — `ADMIN_ID`/`MANAGER_ID`) and the `scheduled_backup_job` JobQueue task (registered in `main.py` via `run_repeating` every 6h — 00:00/06:00/12:00/18:00 Asia/Tashkent, sends to `ADMIN_ID`) both use it. **Prefer the SQL format** — it restores with one command; the JSON fallback is data-only (no schema) and needs `scripts/restore_backup.py`. To force SQL on a host without `pg_dump`, set `PG_DUMP_PATH` or `DB_DOCKER_CONTAINER=my_bot_postgres` in `.env`.
- `scripts/restore_backup.py` — standalone restore tool (reads `DB_*` from `.env`). `.sql.gz`/`.sql` → piped to `psql` (or `docker exec ... psql`). `.json.gz`/`.json` → requires the schema to already exist (`aerich upgrade` first), then `--yes` to TRUNCATE + re-insert all tables with FK checks disabled (`session_replication_role=replica`), JSONB values re-wrapped, and sequences reset via `setval(GREATEST(MAX, 1))`. Both paths are tested against the live schema.
- Schema additions that must reach servers without migration history go through `database/init_db.py::ensure_schema()` (idempotent `ALTER TABLE ... IF NOT EXISTS`, run on every start): `channels.invite_link`, `movie.parts_link` ("Qolgan qismlari" link, edit-menu only), `movie.is_series` (the `📺 Serial` section; the one-time backfill marks parents that have parts only when the column is first created, so an admin's un-flagging survives restarts). It also creates the partial index `idx_user_referred_by` (referral counts) and the premium columns/tables (`_ensure_premium_schema`, which raises on failure because `User` queries need those columns).
- `migrations/models/` — aerich migration history.

### Premium (`services/premium.py`)

- Hidden from users until an owner (`ADMIN_ID`/`MANAGER_ID`) enables it in "👑 VIP sozlamalari" (`admins/premium_admin.py`, callbacks `padm_*`, text steps via `user_data['state'] = "PREM_..."`). Every number (trial minutes, referral need/days), plan, group and contact lives in `PremiumSettings`/`PremiumPlan`, never hard-code them.
- `User.premium_until` changes **only** through `grant_premium()` (row lock, extends remaining time, logs `PremiumGrant`). A payment provider must create a `PremiumOrder` and call `complete_order(order_id, external_id=...)` — idempotent, so duplicate webhooks don't grant twice. Automatic payment is Telegram Stars (`handlers/stars_handler.py`; Telegram requires Stars for digital goods sold inside a bot, plus `/paysupport`): `complete_stars_payment()` is keyed by the charge id, `refund_stars_order()` refunds and subtracts the days. The card path (`services/card_pay.py` + the `cardwatch` service, see `docs/CARD_PAY.md`) gives each order a unique amount (price + 1..20 so'm, enforced by a partial UNIQUE index) and matches it against @HUMOcardbot/@CardXabarBot notices read from the card owner's account via Telethon; when the watcher's Redis heartbeat is missing it falls back to manual admin confirmation. Unrelated transfers of the card owner are never stored or shown. The account is linked from the owner-only card page by QR (`services/card_login.py`, runs in the bot process; unlinking is requested via `state/card.logout` and done by cardwatch). `state/card.session` is a full account credential: never log, commit or copy it.
- Owner-only statistics (groups, sales, trial conversion; periods start at Tashkent midnight): `services/premium_stats.py`, button `padm_stats`.
- Users see the feature as **VIP** (👑); code, tables and callbacks keep the name `premium`.
- VIP movies: `Movie.is_vip` lives on the root movie, parts inherit it (`is_vip_movie()`). Every entry point that opens a movie calls `ensure_movie_access()` (VIP check, then the channel gate), and `open_movie()` re-checks. `has_vip_access()` excludes free-trial users; VIP videos are sent with `protect_content` except to admins.
- Revoking a user's VIP (`revoke_premium()`, owner-only) needs the typed text `BEKOR <id>` within 5 minutes and aborts if `premium_until` changed meanwhile; it is logged as a negative `revoke` grant and never refunds money.
- Order status `rejected` = admin pressed "❌ Pul tushmagan"; it can still become `paid` (by an admin or a late bank notice), so match unpaid orders with `PremiumOrder.UNPAID`.
- Premium users skip the channel gate for movies/AI; entering the premium group calls the gate with `allow_premium=False` (toggle: `group_requires_sub`).
- Premium group: the invite link creates join requests, which `handle_premium_join_request()` approves only for active premium users (a leaked link is useless). `User.premium_chat_id` marks members the bot let in; `expire_members()` (job, every 60 s) removes them after expiry with ban + unban. People added by hand are never removed.
- Referral bonus is credited by `reward_referrer()` after the invited user passes the subscription check, not on `/start` (anti-fake-account).

### Support messages (`handlers/support_handler.py`)

- "✍️ Shu yerda yozish" sets `user_data['state'] = "SUPPORT_contact|SUPPORT_ads"`; `support_input` (group -1, so it also gets photos/files) copies the message to `ADMIN_ID`/`MANAGER_ID` and the "↩️ Javob berish" button (`sup_reply_<id>`) sends the answer back. Menu buttons and commands cancel the state instead of being forwarded. Use `contact_rows(settings)` wherever a "contact the admin" button is needed.
- `utils/profile.py::refresh_profile()` keeps `User.username` current; call it before showing a user to an admin.

### Flood guard (`utils/flood_guard.py`)

- `flood_guard` (`TypeHandler`, group -3, before everything) ignores the excess of one action repeated too fast within 10 s: 5 per command/menu button, 15 per other action (opening movies, text, inline-button prefix), 40 inline queries. **No bans or pauses** (owner's decision): each action is counted separately, so spamming `/start` never blocks searching. Ignored presses get a random joke from `JOKES` (button toasts always, chat messages at most every 5 s). Payments, join requests, membership updates and group chatter are never touched; admins are exempt except for commands/menu buttons; messages use Telegram's timestamp so a backlog after downtime isn't treated as spam.
- Plain `/start` is additionally limited to one reply per 3 s (`START_COOLDOWN` in `handlers/start_handler.py`).

### Access control & gating decorators (`utils/decorators.py`)

- `@admin_required` — allows users whose DB `user_type == 'admin'` OR whose id is `ADMIN_ID`/`MANAGER_ID`; raises `PermissionDenied` otherwise.
- Channel subscription is **lazy**: `/start`, menus, lists, history, referral and search results work without it (and `/start` registers the user right away). The check runs in `ensure_channel_access(update, context, resume=..., action=...)` only where a movie is opened (`/kino`/deep link/inline pick in `inline_movie_command_handler`, `umovie_`/`uwatch_` callbacks, the movie-code text branch of `message_handler`) and for the AI assistant (`@channel_subscription_required` is now just a thin decorator over it). When it blocks, it shows join buttons + a "✅ Tekshirish" button and stores `resume` (`"41"`, `"movie_41"` or `"part_<id>"`) in `user_data['pending_movie']`; `check_subscription_callback` then reopens that movie via `find_movie_by_arg()` + `utils/movie_open.py::open_movie()` (callback updates have no `update.message`, so it sends through `bot`/`chat_id`). New movie entry points must call `ensure_movie_access` (it wraps this check) with a `resume` value.
- `@user_registered_required` — requires the user to exist in DB (have pressed `/start`).

### Models of note

- `Movie` supports self-referencing parts via `parent_movie`/`part_number`, has unique `movie_code`, and stores aggregate rating as `total_rating_sum`/`rating_count` with an `average_rating` property (don't recompute from `Rating` rows on read paths). `movie_quality`/`movie_language` are `CharEnumField`s (`QualityEnum`, `LanguageEnum`).
- `User.user_type` is the `USER_TYPE` enum used by `@admin_required`.
