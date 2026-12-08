"""Posts in the club chat that the api asks for — the Telegram Mini App has no
chat of its own, so what a member does there the bot tells the club, the way
/add and /remove are seen in the chat: a book added (POST /internal/books/announce),
taken out of the queue (POST /internal/books/removed), a recommendation
(POST /internal/recommendations) and its withdrawal (POST /internal/recommendations/withdraw).
All in api/index.py, reached only by the api, with the shared BOT_SECRET."""
import html
import logging
import os

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup

import api_client

logger = logging.getLogger(__name__)

_TELEGRAM_CHAT_ID = os.getenv('TELEGRAM_CHAT_ID', '')
_FRONTEND_URL = os.getenv('FRONTEND_URL', '').rstrip('/')


def _mention(name: str, telegram_id: int | None) -> str:
    """The member as the chat sees them: @username (Telegram makes it a mention itself),
    else the name linked to the account; the name starts with '@' when it's a username."""
    if name.startswith('@'):
        return html.escape(name)
    who = html.escape(name)
    return f'<a href="tg://user?id={telegram_id}">{who}</a>' if telegram_id else who


def book_announcement(name: str, telegram_id: int | None, title: str, author_name: str | None) -> str:
    """The post's HTML: who added it (a mention), title and author, as /add answers."""
    who = _mention(name, telegram_id)
    lines = [f'Новая книга в списке от {who}!', f'Название: «{html.escape(title)}»']
    if author_name:
        lines.append(f'Автор: {html.escape(author_name)}')
    return '\n'.join(lines) + '\n\nУдачи на голосовании. 😈'


async def _chat_name(bot: Bot, member: dict) -> str:
    """'@username' as Telegram has it now, else the first name; the stored names if Telegram won't say."""
    if member.get('telegram_id') and _TELEGRAM_CHAT_ID:
        try:
            user = (await bot.get_chat_member(_TELEGRAM_CHAT_ID, member['telegram_id'])).user
            if user.username:
                return f'@{user.username}'
            if user.first_name:
                return user.first_name
        except Exception:
            logger.warning('get_chat_member failed for the announcement', exc_info=True)
    if member.get('telegram_username'):
        return f"@{member['telegram_username']}"
    return member.get('telegram_fullname') or 'участника клуба'


async def announce_book(bot: Bot, payload: dict) -> dict:
    """Post the new book (with its cover, when there is one) in the club chat.
    Returns where it landed: {'chat_id', 'message_id'}."""
    if not _TELEGRAM_CHAT_ID:
        raise RuntimeError('TELEGRAM_CHAT_ID is not set')
    member = payload.get('member') or {}
    text = book_announcement(await _chat_name(bot, member), member.get('telegram_id'),
                             payload['title'], payload.get('author_name'))
    markup = None
    if _FRONTEND_URL:
        markup = InlineKeyboardMarkup([[
            InlineKeyboardButton('Открыть книгу', url=f'{_FRONTEND_URL}/books/{payload["book_id"]}'),
        ]])

    image = await api_client.fetch_image(payload['cover_url']) if payload.get('cover_url') else None
    if image:
        try:
            sent = await bot.send_photo(chat_id=_TELEGRAM_CHAT_ID, photo=image, caption=text,
                                        parse_mode='HTML', reply_markup=markup)
            return {'chat_id': sent.chat_id, 'message_id': sent.message_id}
        except Exception:
            # the post matters more than its picture
            logger.warning('send_photo failed for book %s, posting text only', payload['book_id'], exc_info=True)
    sent = await bot.send_message(chat_id=_TELEGRAM_CHAT_ID, text=text, parse_mode='HTML', reply_markup=markup)
    return {'chat_id': sent.chat_id, 'message_id': sent.message_id}


def removal_notice(name: str, telegram_id: int | None, title: str, author_name: str | None) -> str:
    """Who took which book out of the queue — present tense, so no guessing the member's gender."""
    book = f'«{html.escape(title)}»' + (f', {html.escape(author_name)}' if author_name else '')
    return f'{_mention(name, telegram_id)} убирает из очереди {book}.'


async def announce_removal(bot: Bot, payload: dict) -> dict:
    """Tell the club chat a book left the queue from the Mini App, as a /remove there would show."""
    if not _TELEGRAM_CHAT_ID:
        raise RuntimeError('TELEGRAM_CHAT_ID is not set')
    member = payload.get('member') or {}
    text = removal_notice(await _chat_name(bot, member), member.get('telegram_id'),
                          payload['title'], payload.get('author_name'))
    sent = await bot.send_message(chat_id=_TELEGRAM_CHAT_ID, text=text, parse_mode='HTML')
    return {'chat_id': sent.chat_id, 'message_id': sent.message_id}


def recommendation_post(name: str, telegram_id: int | None, text: str) -> tuple[str, int]:
    """The stone's post for a recommendation made in the app, and where the
    member's text starts in it (UTF-16 units, as Telegram counts entity offsets)."""
    who = _mention(name, telegram_id)
    head_plain = f'{name} советует:\n'
    html_text = f'{who} советует:\n<blockquote>{html.escape(text)}</blockquote>\nЗаписал в рекомендации на сайте.'
    return html_text, len(head_plain.encode('utf-16-le')) // 2


def entities_within(entities, start: int, length: int) -> list[dict]:
    """The sent post's entities that fall inside the member's text, shifted to
    start at it — links Telegram found there stay links on the site."""
    out = []
    for e in entities or ():
        if e.type == 'blockquote' or e.offset < start or e.offset + e.length > start + length:
            continue
        d = e.to_dict()
        d['offset'] = e.offset - start
        out.append(d)
    return out


async def post_recommendation(bot: Bot, payload: dict) -> dict:
    """The stone tells the club chat what the member recommends; the api then
    saves the recommendation as this post. Returns where it landed, when, and
    the text's own entities."""
    if not _TELEGRAM_CHAT_ID:
        raise RuntimeError('TELEGRAM_CHAT_ID is not set')
    member = payload.get('member') or {}
    text = payload['text']
    html_text, start = recommendation_post(await _chat_name(bot, member), member.get('telegram_id'), text)
    markup = None
    if _FRONTEND_URL:
        markup = InlineKeyboardMarkup([[InlineKeyboardButton('Все рекомендации', url=f'{_FRONTEND_URL}/recommendations')]])
    sent = await bot.send_message(chat_id=_TELEGRAM_CHAT_ID, text=html_text, parse_mode='HTML', reply_markup=markup)
    return {
        'chat_id': sent.chat_id, 'message_id': sent.message_id, 'date': sent.date.isoformat(),
        'entities': entities_within(sent.entities, start, len(text.encode('utf-16-le')) // 2),
    }


WITHDRAWN_TEXT = 'Эту рекомендацию убрали с сайта.'


async def withdraw_recommendation(bot: Bot, payload: dict) -> dict:
    """The member took back a recommendation made in the app: delete the stone's
    post — Telegram lets a bot delete its own only for 48 hours, so an older one
    is rewritten instead, never left saying «Записал в рекомендации»."""
    chat_id, message_id = payload['chat_id'], payload['message_id']
    try:
        await bot.delete_message(chat_id=chat_id, message_id=message_id)
        return {'deleted': True}
    except Exception:
        logger.info('could not delete recommendation post %s, rewriting it', message_id, exc_info=True)
    await bot.edit_message_text(chat_id=chat_id, message_id=message_id, text=WITHDRAWN_TEXT, reply_markup=None)
    return {'deleted': False}
