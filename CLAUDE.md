# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

Telegram bot for a book club: nominations, voting, cover images, discussion recordings. Deployed via Docker on a private VPS, served by uvicorn, receiving Telegram updates over webhook (not polling). All bot-facing text is in Russian — keep new user-facing strings in Russian, matching the existing tone (casual, emoji-sprinkled).

This bot is one of three related repos and only handles the Telegram layer — it has no database of its own:
- **bookclub-api** — stores and serves all data; this bot calls it via `api_client.py`
- **bookclub-frontend** — web dashboard visualizing the same data

## Commands

```bash
python3 -m pytest -p no:cacheprovider                                   # run all tests (from this dir, no venv on the VPS)
python3 -m pytest -p no:cacheprovider tests/test_books_handlers.py      # single file
python3 -m pytest -p no:cacheprovider tests/test_books_handlers.py::TestRemoveBook::test_no_args_shows_help  # single test
```

**Prod deploy** (this VPS, see the root `../CLAUDE.md`): `cd .. && docker compose build chatbot && docker compose up -d chatbot`. Telegram's webhook points at `https://bot.bookclub.narangi.design` → host nginx → this container.

Env vars (in prod they come from the root `../.env` via `docker-compose.yml`, where `API_URL` is overridden to the internal `http://api:8000`):
```
BOT_TOKEN=
API_URL=https://your-api.example.com
BOT_SECRET=
FRONTEND_URL=https://your-frontend.example.com
TELEGRAM_CHAT_ID=  # club group chat id — deadline/meeting announcement target; also limits the welcome message to that chat
MEETING_ZOOM_URL=  # optional — the club's permanent Zoom link for /meeting announcements and reminders
```

There is no local polling mode. Running the bot outside prod would need its own public URL + `setWebhook` — and pointing the real bot's webhook elsewhere takes prod offline, so test via the unit tests instead.

## Architecture

**Request flow:** Telegram → webhook POST `/` (`api/index.py`; 403 unless the `X-Telegram-Bot-Api-Secret-Token` header equals `TELEGRAM_WEBHOOK_SECRET`, the `secret_token` given to `setWebhook`) → single FastAPI `app` served directly by uvicorn → `Update` dispatched through a python-telegram-bot `Application` whose handlers are all registered once in `_build_app()`. The `Application` is built at module import time (not per-request) and lazily `initialize()`d on first webhook call.

**Layering:** `handlers/*.py` (Telegram-facing: parse commands/callbacks, format Russian reply text) → `api_client.py` (every call goes through `_call` on one shared `httpx.AsyncClient`: `bot=True` → `/api/bot/...` with the `x-bot-secret` header, `bot=False` → a public `/api/...` endpoint; 30s timeout; also `fetch_image` for cover previews) → external API. Handlers never call httpx directly; all network I/O goes through `api_client`. Each handler function wraps its `api_client` call in try/except and replies with a Russian fallback message on failure — no exceptions should escape a handler.

**Callback data conventions:** Inline keyboard `callback_data` is colon-delimited (`source:book_id:ref_id`, `remove:book_id`, `pick_cover:book_id`, `pick_disc:book_id`) and prefix constants (`REMOVE`, `PICK_COVER`, `PICK_DISCUSSION`, `COVER_*`) are defined in `handlers/books.py` and imported into `api/index.py` to build the `CallbackQueryHandler` patterns — keep new callback prefixes consistent with this and register the pattern in `_build_app()`.

**Stateless-by-design patterns** (see README's "Technical decisions" for the reasoning): cover callback data encodes just enough (`source:book_id:ref_id`) for the api to rebuild the image URL (`PUT /api/bot/books/{id}/cover_ref`) — the bot never builds cover URLs itself; the discussion URL is round-tripped through the bot message text itself rather than stored server-side. The one place mutable in-memory state is used is `context.bot_data['pending_cover_<message_id>']`, tracking an outstanding cover-upload-by-photo request between the prompt and the user's photo reply (`MessageHandler(filters.PHOTO & filters.REPLY, uploadCoverPhoto)`).

**Poll flow:** `/create_poll` samples 12 `to_read` books via `api_client.get_poll_candidates`, sends a Telegram poll, then persists it via `api_client.create_poll`. `/results` and `/second_round` both read the `Poll` off `update.message.reply_to_message.poll` and go through the same `api_client.save_poll_results` call (idempotent — safe to call again if votes are already stored) to get back a winner or a tie. `/second_round` only proceeds if the backend reports `tied_books`, creating a `stage=2` poll linked via `parent_poll_id`. Poll option formatting for both stages goes through the shared `_poll_options`/`_format_book` helpers in `handlers/polls.py`.

**Survey flow (Book of the Year, `handlers/survey.py`):** entirely separate from the poll system above — `/survey_start` and `/finalize` just call public/bot-secret `bookclub-api` endpoints (`/api/survey/*`, `POST /api/bot/survey/finalize`) and announce the JSON result; no bot-side state. `/finalize` closes the award one step per run, whichever step the api finds it at, so the same command serves both stages and is safe to repeat — its response's `status` drives which message goes out: `still_open` (before the deadline, nothing counted) | `finalized` (answers counted; `tiebreak_opened` → second-round invite) | `pending_tiebreak` (second round still running, with its deadline) | `tiebreak_closed` (second round counted, winner set) | `tiebreak_tied` (tied again — settle by hand) | `already_closed`. Only «Книга года» ever gets a second round — tied anti-books share the place. The one bit of actual bot-side logic is `announceDeadlineWhenReached`, an `asyncio.sleep`-based background task started once in `api/index.py`'s FastAPI startup event — not PTB's `JobQueue`, since that needs `Application.start()`, which this webhook-driven bot never calls (only the lazy `initialize()` in the webhook handler). Recomputes the remaining time on every process restart, so a redeploy before the deadline just reschedules correctly, and on waking it rereads the date (the api's `surveys` row) and sleeps on if it was moved later; a restart *after* the deadline stays quiet rather than re-announcing (`/finalize` still works by hand regardless). `/survey_start`, `/survey_remind` and `/finalize` are club-admin-only (the `_admin_only` decorator: `get_chat_member` in `TELEGRAM_CHAT_ID`, wherever the command is sent from). `/survey_start` it opens the year's survey (`POST /api/bot/survey/open`; until then the site shows a stub and the api takes no answers) and then announces it; the reminder and the deadline post recheck `opened_at` when they wake, so an unopened survey gets neither. `/survey_start` and the deadline reminder go out as photos with captions — the images live in `assets/award/` (rendered from the design canvas, not generated here); the reminder is a second background task of the same kind, `remindBeforeDeadline`, posting at noon two days before the deadline's date (the image says «3 дня»), with `/survey_remind` to send it by hand.

**Other handlers:** `handlers/search.py` (`/search` → `GET /api/bot/books/lookup`, all statuses), `handlers/recommendations.py` (`/recommend` as a reply → `POST /api/bot/recommendations`, snapshots the replied-to message's text + entities; shown on the site's `/recommendations` page), `handlers/welcome.py` (`NEW_CHAT_MEMBERS` → greeting with what the club is doing from public `/api/club-status` (`reading` → the current book, `choosing` → a poll is open, `unknown` → no line), only in `TELEGRAM_CHAT_ID`'s chat when set).

**Meetings (`handlers/meetings.py`, `handlers/meeting_time.py`):** `/meeting` takes the date+time from free Russian text — its own args first, else the message it replies to — via the hand-rolled, unit-tested parser in `meeting_time.py` (`extract` date and time separately → `merge` → `resolve`; Moscow time, 1–11 o'clock without «утра» = p.m. since the club never meets before noon, `tzdata` in requirements for the slim image). It's a stateless conversation: complete → confirm (`meeting_ok:<unix_ts>` / `meeting_no`); incomplete/wrong → a question showing what was understood (`🗓 Дата:` / `🕖 Время:` lines, ending with `↩️ Ответь на это сообщение`), and a plain-text reply to it (`answerMeetingQuestion`, a `TEXT & REPLY` MessageHandler that ignores other replies) fills in or corrects those parts; ❌ turns the confirmation into such a question; the book line (the current book from public `/api/club-status` — the api owns that definition, don't recompute it here) is round-tripped through the confirmation text. The bot's pinned announcement in `TELEGRAM_CHAT_ID` *is* its state; after a successful announcement it also sends a copy to the api (`api_client.save_meeting` → `POST /api/bot/meetings`, failure only logged) for the Mini App's meeting row — the bot never reads it back. A new `/meeting` finds the previous one as the chat's pinned message (`get_chat().pinned_message`, from the bot itself), unpins it and announces "перенесено". The reminder is an in-process asyncio task (`_arm_reminder`); `restoreMeetingReminder` (startup) re-arms it by reading the time back from the pinned announcement (`parse_announced_time`), so a restart in the last hour before the meeting skips the reminder; a meeting announced ≤4h ahead (`NO_REMINDER_WITHIN_MINUTES`) gets no reminder at all. Zoom link: fixed, `MEETING_ZOOM_URL`.

**Shared helpers (`handlers/common.py`):** `book_label(book, as_html=False)` — «Название», Автор, the one way the bot names a book (lists, buttons, poll options, /search, welcome); `sleep_until(when)` — the base of every timer (survey reminder and deadline post via `survey._post_at`, the meeting reminder).

## Testing conventions

- Tests mock `api_client` functions at the point they're imported into each handler module (e.g. `patch('handlers.books.api_client.search_books_to_remove', ...)`), not `api_client` itself — follow this when adding tests for a new handler.
- `Update`/`Context` objects are hand-built `MagicMock`/`AsyncMock` (see helpers at the top of each test file, or `tests/fixtures.py`'s `make_update`/`make_context`/`make_poll_update`) rather than constructed via `telegram`'s real classes.
- Async tests are marked individually with `@pytest.mark.asyncio` (no global `asyncio_mode` config).
- `tests/fixtures.py` mirrors the real backend schema (authors/members/books/polls/poll_votes) — reuse it instead of inventing ad hoc fixtures when a test needs realistic data shapes.
