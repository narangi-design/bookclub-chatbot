"""Club meetings: /meeting announces the next one in the club chat (pinned,
with notification) and reminds REMINDER_LEAD_MINUTES before the start —
unless it was announced less than NO_REMINDER_WITHIN_MINUTES ahead, when the
announcement itself is fresh enough.

Each confirmed announcement is saved in the api (POST /api/bot/meetings —
also the Mini App's «Встреча» row), and that copy is how the bot finds its
previous one (`_previous_announcement`) — not «the chat's pinned message»,
since the club pins polls, files and posts over it:
- rescheduling = a new /meeting; the bot unpins its previous announcement
  and says "перенесено";
- the reminder is an in-process asyncio task, and on startup
  `restoreMeetingReminder` re-arms it from that announcement. A restart
  inside the last hour before the meeting skips the reminder (there's no way
  to know whether it already went out).
Announcements from before the api kept them are still found as the pinned
message (also the fallback while the api is down).

/meeting starts a short conversation. The date and time come from free text
(the command's own args, the message it replies to, and plain-text replies
to the bot's questions — see meeting_time.extract/merge). Complete → a
confirmation with ✅/❌; incomplete or wrong → a question showing what was
understood (🗓 Дата / 🕖 Время lines) that a reply can fill in or correct;
❌ turns the confirmation into such a question too. All of it is stateless:
what's known so far lives in the question's own text. The book
line is round-tripped through the confirmation message's text, like the
discussion URL in handlers/books.py. The Zoom link is fixed: MEETING_ZOOM_URL.
"""
import asyncio
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions, ReplyParameters, Update
from telegram.ext import ContextTypes

import api_client
from handlers.common import sleep_until
from handlers.meeting_time import (
    Parts, ParseResult, extract, merge, resolve, parse_announced_time, format_day, format_meeting_time,
)

logger = logging.getLogger(__name__)

_TELEGRAM_CHAT_ID = os.getenv('TELEGRAM_CHAT_ID', '')
_ZOOM_URL = os.getenv('MEETING_ZOOM_URL', '')

MEETING_OK = 'meeting_ok'
MEETING_NO = 'meeting_no'

REMINDER_LEAD_MINUTES = 60
# Announced this close to the start (or closer) → no separate reminder
NO_REMINDER_WITHIN_MINUTES = 4 * 60

_NO_PREVIEW = LinkPreviewOptions(is_disabled=True)
_BOOK_LINE_RE = re.compile(r'^📖 .+$', re.MULTILINE)

# The one pending reminder — a new /meeting replaces it.
_reminder_task: asyncio.Task | None = None

# Every question the bot asks in a /meeting conversation ends with this line;
# a text reply to such a message continues the conversation.
_REPLY_MARKER = '↩️ Ответь на это сообщение'
_DATE_LINE_RE = re.compile(r'^🗓 Дата: (.+)$', re.MULTILINE)
_TIME_LINE_RE = re.compile(r'^🕖 Время: (\d{1,2}):(\d{2})$', re.MULTILINE)
_MISSING = '—'

# error → (header, what to reply with)
_QUESTIONS = {
    'nothing': ('🤔 Когда заседание?',
                'датой и временем — например, «в субботу в 19:00» или «14.12 в восемь».'),
    'no_time': ('🤔 Не хватает времени.', 'временем — например, «в 19:00» или «в восемь».'),
    'no_date': ('🤔 Не хватает даты.', 'датой — например, «в субботу», «завтра» или «14.12».'),
    'past': ('🙃 Это время уже прошло.', 'правильной датой или временем.'),
    'invalid': ('🙃 Такой даты не бывает.', 'правильной датой.'),
    'edit': ('✏️ Что поправить?', 'новой датой и/или временем — остальное оставлю как есть.'),
}


def _club_chat_id(fallback: int) -> int:
    return int(_TELEGRAM_CHAT_ID) if _TELEGRAM_CHAT_ID else fallback


def _current_book_line(book: dict | None) -> str | None:
    """The current book (api's /api/club-status) — the one the meeting is about."""
    if not book:
        return None
    author = book.get('author_name')
    return f'📖 «{book["title"]}» — {author}' if author else f'📖 «{book["title"]}»'


def _meeting_text(header: str, book_line: str | None, starts_at: datetime, now: datetime,
                  was: datetime | None = None, footer: str | None = None) -> str:
    """Shared layout for the announcement and the reminder."""
    lines = [header, '']
    if book_line:
        lines.append(book_line)
    lines.append(f'🗓 {format_meeting_time(starts_at, now)}')
    if was:
        lines.append(f'(было: {format_meeting_time(was, now)})')
    if _ZOOM_URL:
        lines.append(f'🔗 {_ZOOM_URL}')
    if footer:
        lines += ['', footer]
    return '\n'.join(lines)


async def _pinned_announcement(bot: Bot, chat_id: int):
    """The chat's pinned message, if it's one of our announcements:
    (message, starts_at) or None."""
    try:
        chat = await bot.get_chat(chat_id)
    except Exception:
        logger.info('get_chat %s failed', chat_id, exc_info=True)
        return None
    pinned = chat.pinned_message
    if pinned is None or pinned.from_user is None or pinned.from_user.id != bot.id:
        return None
    starts_at = parse_announced_time(pinned.text, pinned.date)
    return (pinned, starts_at) if starts_at else None


@dataclass
class _Announcement:
    message_id: int
    starts_at: datetime
    announced_at: datetime
    book_line: str | None  # known only from a pinned message's text


async def _previous_announcement(bot: Bot, chat_id: int) -> _Announcement | None:
    """The bot's last meeting announcement in the chat: the api's copy, or the
    pinned message if that's ours and newer (one from before the api kept
    them, or one whose save failed) — whichever was posted later."""
    found: list[_Announcement] = []
    try:
        saved = await api_client.get_latest_meeting()
    except Exception:
        logger.warning('could not read the last meeting from the api', exc_info=True)
        saved = None
    if saved and int(saved['chat_id']) == chat_id:
        found.append(_Announcement(int(saved['message_id']), datetime.fromisoformat(saved['starts_at']),
                                   datetime.fromisoformat(saved['created_at']), None))
    pinned = await _pinned_announcement(bot, chat_id)
    if pinned:
        message, starts_at = pinned
        book = _BOOK_LINE_RE.search(message.text or '')
        found.append(_Announcement(message.message_id, starts_at, message.date, book.group(0) if book else None))
    return max(found, key=lambda a: a.message_id, default=None)


async def _send_reminder_at(bot: Bot, chat_id: int, announce_id: int, starts_at: datetime,
                            book_line: str | None) -> None:
    # _arm_reminder only arms it while that moment is still ahead
    await sleep_until(starts_at - timedelta(minutes=REMINDER_LEAD_MINUTES))
    try:
        await bot.send_message(
            chat_id=chat_id,
            text=_meeting_text('⏰ Заседание через час!', book_line, starts_at, datetime.now(timezone.utc)),
            reply_parameters=ReplyParameters(message_id=announce_id, allow_sending_without_reply=True),
            link_preview_options=_NO_PREVIEW,
        )
    except Exception:
        logger.warning('meeting reminder failed', exc_info=True)


def _wants_reminder(starts_at: datetime, announced_at: datetime) -> bool:
    return (starts_at - announced_at).total_seconds() > NO_REMINDER_WITHIN_MINUTES * 60


def _arm_reminder(bot: Bot, chat_id: int, announce_id: int, starts_at: datetime, announced_at: datetime,
                  book_line: str | None) -> bool:
    """Replace the pending reminder. Returns False (and arms nothing) when the
    announcement went out too close to the start to need one, or when the
    reminder time has already passed (a restart inside the last hour)."""
    global _reminder_task
    if _reminder_task is not None:
        _reminder_task.cancel()
        _reminder_task = None
    if not _wants_reminder(starts_at, announced_at):
        return False
    if (starts_at - datetime.now(timezone.utc)).total_seconds() <= REMINDER_LEAD_MINUTES * 60:
        return False
    _reminder_task = asyncio.create_task(_send_reminder_at(bot, chat_id, announce_id, starts_at, book_line))
    return True


def _question_text(kind: str, result: ParseResult, now: datetime) -> str:
    """What the bot understood so far, and what to reply with. The 🗓/🕖
    lines are read back by _known_parts when the reply comes in."""
    header, hint = _QUESTIONS[kind]
    if result.bad_date:
        day = f'{result.bad_date} ❌'
    elif result.day:
        day = format_day(result.day, now)
    else:
        day = _MISSING
    at = f'{result.time:%H:%M}' if result.time else _MISSING
    return '\n'.join([
        header, '',
        'Вот что я понял:',
        f'🗓 Дата: {day}',
        f'🕖 Время: {at}', '',
        f'{_REPLY_MARKER} {hint}',
        'Время московское.',
    ])


def _is_meeting_question(message, bot_id: int) -> bool:
    return (message is not None and message.from_user is not None and message.from_user.id == bot_id
            and _REPLY_MARKER in (message.text or ''))


def _known_parts(question_text: str) -> Parts:
    """Parts the bot already showed in one of its questions."""
    date_spec = None
    m = _DATE_LINE_RE.search(question_text)
    if m and m.group(1) != _MISSING and '❌' not in m.group(1):
        date_spec = extract(m.group(1)).date
    t = _TIME_LINE_RE.search(question_text)
    # Read the shown 24h time as is — re-extracting "11:00" would apply the p.m. default again
    return Parts(date=date_spec, time=time(int(t.group(1)), int(t.group(2))) if t else None)


def _parts_from(message, bot_id: int) -> Parts:
    if message is None:
        return Parts()
    if _is_meeting_question(message, bot_id):
        return _known_parts(message.text)
    return extract(message.text or message.caption or '')


async def _propose(msg, parts: Parts) -> None:
    """Next step of the conversation: confirmation if the date and time are
    complete, otherwise a question showing what's understood so far."""
    now = datetime.now(timezone.utc)
    result = resolve(parts, now)
    if result.starts_at is None:
        await msg.reply_text(_question_text(result.error, result, now))
        return

    try:
        book_line = _current_book_line((await api_client.get_club_status())['current_book'])
    except Exception:
        # The book is a nice-to-have — announce without it
        logger.warning('fetching current book for /meeting failed', exc_info=True)
        book_line = None

    lines = ['Назначаем заседание?', '']
    if book_line:
        lines.append(book_line)
    lines.append(f'🗓 {format_meeting_time(result.starts_at, now)}')
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton('✅ Да', callback_data=f'{MEETING_OK}:{int(result.starts_at.timestamp())}'),
        InlineKeyboardButton('❌ Нет, не то', callback_data=MEETING_NO),
    ]])
    await msg.reply_text('\n'.join(lines), reply_markup=keyboard)


async def scheduleMeeting(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/meeting [text], optionally as a reply. The command's own text wins
    over the replied-to message, so "/meeting в 20:00" as a reply corrects
    just the time; with nothing at all, the bot asks."""
    msg = update.message
    own = extract(' '.join(context.args or []))
    await _propose(msg, merge(own, _parts_from(msg.reply_to_message, context.bot.id)))


async def answerMeetingQuestion(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """A plain-text reply to one of the bot's /meeting questions: fill in or
    correct what the question showed. Replies to anything else are ignored."""
    msg = update.message
    target = msg.reply_to_message
    if not _is_meeting_question(target, context.bot.id):
        return
    await _propose(msg, merge(extract(msg.text or ''), _known_parts(target.text)))


async def cancelMeetingDraftCallback(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    """❌ on the confirmation: turn it into a question, keeping what was
    understood, so a reply can correct just the wrong part."""
    query = update.callback_query
    await query.answer()
    starts_at = parse_announced_time(query.message.text, query.message.date)
    result = ParseResult()
    if starts_at:
        result.day, result.time = starts_at.date(), starts_at.time()
    await query.edit_message_text(_question_text('edit', result, datetime.now(timezone.utc)))


async def confirmMeetingCallback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    ts = query.data.split(':')[1]

    # Removing the keyboard first doubles as a lock against a double tap:
    # the second tap's edit fails ("message is not modified") and stops here.
    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except Exception:
        await query.answer()
        return
    await query.answer()

    now = datetime.now(timezone.utc)
    starts_at = datetime.fromtimestamp(int(ts), timezone.utc)
    if starts_at <= now:
        await query.edit_message_text('Это время уже прошло — пришли /meeting заново.')
        return
    book = _BOOK_LINE_RE.search(query.message.text or '')
    book_line = book.group(0) if book else None

    bot = context.bot
    here = query.message.chat.id
    chat_id = _club_chat_id(here)
    previous = await _previous_announcement(bot, chat_id)
    was = previous.starts_at if previous and previous.starts_at > now and previous.starts_at != starts_at else None

    header = '⚠️ Заседание перенесено!' if was else '📚 Назначено заседание клуба!'
    will_remind = _wants_reminder(starts_at, now)
    try:
        sent = await bot.send_message(
            chat_id=chat_id,
            text=_meeting_text(header, book_line, starts_at, now, was=was,
                               footer='Напомню за час до начала ⏰' if will_remind else None),
            link_preview_options=_NO_PREVIEW,
        )
    except Exception:
        logger.warning('meeting announcement failed', exc_info=True)
        await query.edit_message_text('Не смог отправить анонс в чат клуба 😔 Попробуй ещё раз: /meeting')
        return

    if previous:
        try:
            await bot.unpin_chat_message(chat_id=chat_id, message_id=previous.message_id)
        except Exception:
            logger.info('unpin of previous meeting announcement failed', exc_info=True)
    pinned = True
    try:
        await bot.pin_chat_message(chat_id=chat_id, message_id=sent.message_id, disable_notification=False)
    except Exception:
        logger.info('pin of meeting announcement failed', exc_info=True)
        pinned = False

    _arm_reminder(bot, chat_id, sent.message_id, starts_at, now, book_line)

    try:
        # The app's «Встреча» row reads this; the chat announcement works without it
        await api_client.save_meeting(starts_at.isoformat(), chat_id, sent.message_id)
    except Exception:
        logger.warning('saving the meeting to the api failed', exc_info=True)

    if pinned and chat_id == here:
        # The pinned announcement right below says it all — drop the draft
        try:
            await query.delete_message()
            return
        except Exception:
            pass
    await query.edit_message_text(
        '✅ Анонс в чате клуба.' if pinned else
        '✅ Анонс отправил, но закрепить не смог — дайте мне право закреплять сообщения.'
    )


async def restoreMeetingReminder(bot: Bot) -> None:
    """Started once at process startup: re-arm the reminder for the last
    announcement, if it was posted early enough to need one (judged by its
    send date) and the reminder time is still ahead."""
    if not _TELEGRAM_CHAT_ID:
        return
    chat_id = int(_TELEGRAM_CHAT_ID)
    found = await _previous_announcement(bot, chat_id)
    if not found:
        return
    book_line = found.book_line
    if book_line is None:
        try:
            book_line = _current_book_line((await api_client.get_club_status())['current_book'])
        except Exception:
            logger.info('no book line for the restored reminder', exc_info=True)
    if _arm_reminder(bot, chat_id, found.message_id, found.starts_at, found.announced_at, book_line):
        logger.info('meeting reminder restored for %s', found.starts_at.isoformat())
