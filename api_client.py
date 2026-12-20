"""The bot's only door to bookclub-api (and to the outside web, for cover
previews). Every call goes through `_call` on one shared httpx.AsyncClient —
truly async, so a slow request never blocks the bot's single event loop for
other updates, and connections to the api are reused."""
import os

import httpx
from dotenv import load_dotenv

load_dotenv()

_API_URL = os.getenv('API_URL', 'http://localhost:8000')
_HEADERS = {'x-bot-secret': os.getenv('BOT_SECRET', '')}

_client = httpx.AsyncClient(timeout=httpx.Timeout(30.0))


async def _call(method: str, path: str, *, bot: bool = True, headers: dict | None = None, **kwargs):
    """`bot=True` → /api/bot/<path> with the shared secret; `bot=False` → a
    public /api/<path> endpoint, the same data the site reads. Raises on a
    non-2xx answer; returns the decoded JSON."""
    url = f'{_API_URL}/api/bot{path}' if bot else f'{_API_URL}/api{path}'
    response = await _client.request(
        method, url, headers={**(_HEADERS if bot else {}), **(headers or {})}, **kwargs,
    )
    response.raise_for_status()
    return response.json()


async def fetch_image(url: str) -> bytes | None:
    """A cover preview from Google Books/LitRes; None when it can't be had."""
    try:
        response = await _client.get(url, timeout=10, follow_redirects=True)
    except httpx.HTTPError:
        return None
    return response.content if response.status_code == 200 else None


# --- books ---

async def get_poll_candidates(n: int = 4) -> list[dict]:
    return await _call('GET', '/poll-candidates', params={'n': n})


async def add_book(title: str, author_name: str, telegram_id: int,
                   telegram_username: str | None = None, telegram_fullname: str | None = None) -> dict:
    """{'ok': True, 'book_id': …} or {'exists': True, 'existing_title': '…'}"""
    return await _call('POST', '/books', json={
        'title': title, 'author_name': author_name, 'telegram_id': telegram_id,
        'telegram_username': telegram_username, 'telegram_fullname': telegram_fullname,
    })


async def get_member_books(telegram_id: int, telegram_username: str | None = None) -> list[dict]:
    params = {'telegram_username': telegram_username} if telegram_username else {}
    return await _call('GET', f'/members/{telegram_id}/books', params=params)


async def search_books_to_remove(q: str) -> list[dict]:
    return await _call('GET', '/books/search', params={'q': q})


async def lookup_books(q: str) -> list[dict]:
    """/search — all statuses, with who/when/status/discussion_url per book."""
    return await _call('GET', '/books/lookup', params={'q': q})


async def get_recently_read(n: int = 5) -> list[dict]:
    return await _call('GET', '/books/recently-read', params={'n': n})


async def save_discussion_url(book_id: int, discussion_url: str) -> None:
    await _call('PUT', f'/books/{book_id}/discussion_url', json={'discussion_url': discussion_url})


async def get_books_without_cover() -> list[dict]:
    return await _call('GET', '/books/without-cover')


async def get_book_covers(book_id: int) -> list[dict]:
    """[{source, ref_id, url}] — candidates for the picker."""
    return await _call('GET', f'/books/{book_id}/covers')


async def save_cover_ref(book_id: int, source: str, ref_id: str) -> dict:
    """Stores a cover picked from get_book_covers; {'ok': True, 'title': '…'}"""
    return await _call('PUT', f'/books/{book_id}/cover_ref', json={'source': source, 'ref_id': ref_id})


async def save_cover_bytes(book_id: int, image_bytes: bytes, content_type: str = 'image/jpeg') -> dict:
    """{'ok': True, 'title': '…'}"""
    return await _call('PUT', f'/books/{book_id}/cover', content=image_bytes, headers={'Content-Type': content_type})


async def remove_book(book_id: int) -> bool:
    return (await _call('DELETE', f'/books/{book_id}')).get('found', False)


async def add_recommendation(chat_id: int, message_id: int, text: str, entities: list[dict],
                             message_date: str, author: dict, saved_by: dict) -> bool:
    """author/saved_by: {'telegram_id', 'telegram_username', 'telegram_fullname'}.
    Returns False if this message was already saved."""
    result = await _call('POST', '/recommendations', json={
        'chat_id': chat_id, 'message_id': message_id, 'text': text, 'entities': entities,
        'message_date': message_date, 'author': author, 'saved_by': saved_by,
    })
    return result['created']


# --- polls ---

async def create_poll(stage: int, date: str, telegram_poll_id: str, book_ids: list[int],
                      parent_poll_id: int | None = None) -> dict:
    return await _call('POST', '/polls', json={
        'stage': stage, 'date': date, 'telegram_poll_id': telegram_poll_id,
        'book_ids': book_ids, 'parent_poll_id': parent_poll_id,
    })


async def save_poll_results(telegram_poll_id: str, total_voters: int, options: list[dict]) -> dict:
    return await _call('POST', '/polls/results', json={
        'telegram_poll_id': telegram_poll_id, 'total_voters': total_voters, 'options': options,
    })


async def get_unresolved_tie() -> dict | None:
    """{'poll_id', 'books': [{id, title, author_name}]} — the tie of the latest
    poll that nothing settled, or None."""
    return (await _call('GET', '/choice/tie'))['tie']


async def choose_book(book_id: int) -> dict:
    """/choose: the club reads this queued book next without a poll. The api
    decides 'tiebreak' (a book out of an unresolved tie) or 'decision';
    returns that `method` and the same card fields as a poll winner. A book
    that isn't in the queue (anymore) → HTTPStatusError 409."""
    return await _call('POST', f'/books/{book_id}/choose')


async def get_club_status() -> dict:
    """{'current_book': {id, title, author_id, author_name, ...} | None,
    'state': 'reading' | 'choosing' | 'unknown'} — the api's one definition."""
    return await _call('GET', '/club-status', bot=False)


async def get_latest_meeting() -> dict | None:
    """The last confirmed announcement {starts_at, chat_id, message_id, created_at}, or None."""
    return (await _call('GET', '/meetings/latest'))['meeting']


async def save_meeting(starts_at: str, chat_id: int, message_id: int) -> dict:
    """A confirmed /meeting announcement, so the app knows the next meeting."""
    return await _call('POST', '/meetings', json={
        'starts_at': starts_at, 'chat_id': chat_id, 'message_id': message_id,
    })


# --- the Book of the Year survey ---

async def get_survey_meta() -> dict:
    return await _call('GET', '/survey/meta', bot=False)


async def open_survey() -> dict:
    """Opens this year's survey (idempotent)."""
    return await _call('POST', '/survey/open')


async def finalize_survey() -> dict:
    """The same aggregation as finalize_survey.py's CLI, so /finalize needs no shell access."""
    return await _call('POST', '/survey/finalize')
