# bookclub-chatbot

Telegram bot for a book club. Handles nominations, voting, cover images, and discussion recordings. Runs in Docker on a private VPS, served by uvicorn, receiving updates via webhook.

Part of the [Book Club](https://github.com/stars/narangi-design/lists/book-club) project — all bot data is stored and served through [Book Club API](https://github.com/narangi-design/bookclub-api), and the same data is visualised in the [Web Dashboard](https://github.com/narangi-design/bookclub-frontend).

> All bot messages and club content are in Russian.

---

## Stack

- **python-telegram-bot 22.7** — command and callback handlers
- **FastAPI** + **uvicorn** — webhook server, run in Docker on a private VPS
- **httpx** — requests to bookclub-api and cover image downloading

---

## Commands

| Command | Description |
|---|---|
| `/add Author — Title` | Nominate a book |
| `/remove Title` | Remove your nomination |
| `/my_books` | List your current nominations |
| `/create_poll` | Start a vote (weighted sample of 12 books) |
| `/results` | Save poll results — reply to a closed poll |
| `/second_round` | Start a runoff vote when the first round is tied — reply to the tied poll |
| `/choose [Title]` | Club admins: the club reads a queued book next without a poll — «вне очереди», or out of an unresolved tie (bare `/choose` offers the tied books) |
| `/cover` | Add a cover image to a book that doesn't have one |
| `/discussion` | Attach a discussion recording to a book — reply to the video message |
| `/search query` | Find a book by title or author (any status) |
| `/recommend` | Save the replied-to message to the site's recommendations page |
| `/survey_start` | Announce the Book of the Year survey (with its image) |
| `/survey_remind` | Post the survey deadline reminder (also sent automatically 2 days before the deadline date) |
| `/finalize` | Tally the Book of the Year survey and announce results (or the «Книга года» second round) |

New members joining the club chat get an automatic welcome message.

---

## Getting started

**Prerequisites:** Python 3.11+

```bash
pip install -r requirements.txt
```

Env vars (in prod: the root `.env` of the compose stack):
```
BOT_TOKEN=
API_URL=https://your-api.example.com
BOT_SECRET=
FRONTEND_URL=https://your-frontend.example.com   # used to build /survey and /survey/results links in survey announcements
TELEGRAM_CHAT_ID=   # club group chat id — where the survey deadline announcement gets posted (see handlers/survey.py's announceDeadlineWhenReached)
```

In production the bot runs as the `chatbot` service of the project's `docker compose` stack on the VPS and receives updates via webhook at `https://bot.bookclub.narangi.design`. There is no polling mode.

### Tests

```bash
python3 -m pytest
```

---

## Technical decisions

### Stateless cover callbacks
Cover callback data encodes `source:book_id:ref_id`. The api rebuilds the actual image URL from these parts (`PUT /api/bot/books/{id}/cover_ref`). This avoids storing URLs in the message or in server state, and keeps the URL formats in one place.

### Discussion URL from message text
The discussion URL is stored in the bot message text itself (as the last line). The callback handler reads it back from there. No session state needed.

### Shared poll formatting
Both stage-1 and stage-2 polls use a single `_poll_options` helper that formats book entries. `member_display_name` and `author_name` are included when present and omitted when not — so the same function works for both the full candidate list and the shorter runoff list.

### Voting through save_poll_results
Both `/results` and `/second_round` go through the same `save_poll_results` API call. The call is idempotent: if votes are already stored it skips insertion and re-evaluates the result. This avoids duplicating the winner/tie logic in two places.

---

## Future improvements

- Automated weekly rubric posts via a scheduled job on the VPS (reading tips, anniversaries, etc.)
- Extract discussion recording duration from the video message metadata
---

## File structure

```
api/index.py        # FastAPI app, handler registration
handlers/
  books.py          # /add, /remove, /my_books, /cover, /discussion
  polls.py          # /create_poll, /results, /second_round
  choose.py         # /choose — a book chosen without a poll
  survey.py         # /survey_start, /survey_remind, /finalize, reminder + deadline announcements
  search.py         # /search
  recommendations.py # /recommend
  welcome.py        # greeting for new chat members
  common.py         # /help, /hello, /myid
api_client.py       # HTTP client for bookclub-api
tests/              # pytest tests for handlers
```
