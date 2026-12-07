import functools
import os
from datetime import datetime, timedelta
from pathlib import Path

from telegram import Bot, Update
from telegram.ext import ContextTypes

import api_client
from handlers.common import sleep_until

_FRONTEND_URL = os.getenv('FRONTEND_URL', '').rstrip('/')
_TELEGRAM_CHAT_ID = os.getenv('TELEGRAM_CHAT_ID', '')

# Post images, rendered from the design canvas («Премия в соцсетях»)
_ASSETS = Path(__file__).resolve().parent.parent / 'assets' / 'award'
_OPEN_IMAGE = _ASSETS / 'survey-open.png'
_REMIND_IMAGE = _ASSETS / 'survey-remind.png'

# The reminder goes out at noon two days before the deadline's date, i.e. with
# three days left counting the deadline day — the image says «3 дня»
REMIND_DAYS_BEFORE = 2
REMIND_HOUR = 12

_MONTHS = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
           'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря']

_ERROR_TEXT = 'Не удалось получить данные опроса. Попробуй ещё раз или позови админа.'


def _survey_link() -> str:
    return f'{_FRONTEND_URL}/survey' if _FRONTEND_URL else '/survey'


def _results_link() -> str:
    return f'{_FRONTEND_URL}/survey/results' if _FRONTEND_URL else '/survey/results'


def _format_date(iso: str) -> str:
    return datetime.fromisoformat(iso).strftime('%d.%m.%Y')


def _format_day(iso: str) -> str:
    """«8 января» — the deadline's own date (its ISO string carries Moscow time)."""
    d = datetime.fromisoformat(iso)
    return f'{d.day} {_MONTHS[d.month - 1]}'


def _start_text(meta: dict) -> str:
    return (
        f'🏆 Стартовала премия «Книга года {meta["year"]}»!\n\n'
        f'Отмечайте любимые и нелюбимые книги года и делитесь мыслями в открытом '
        f'обращении — ответ можно менять сколько угодно раз до {_format_day(meta["deadline"])}.\n\n'
        f'{_survey_link()}'
    )


def _remind_text(meta: dict) -> str:
    return (
        f'⏳ До конца голосования за «Книгу года {meta["year"]}» осталось три дня — '
        f'ответы принимаются до {_format_day(meta["deadline"])} включительно.\n\n'
        f'Кто ещё не отметил любимые и нелюбимые книги — самое время 👇\n'
        f'{_survey_link()}'
    )


def remind_at(deadline_iso: str) -> datetime:
    deadline = datetime.fromisoformat(deadline_iso)
    return deadline.replace(hour=REMIND_HOUR, minute=0, second=0, microsecond=0) - timedelta(days=REMIND_DAYS_BEFORE)


def _tiebreak_invite_text(deadline_iso: str) -> str:
    # Only «Книга года» ever goes to a second round — tied anti-books share the place
    return (
        f'⚖️ Ничья за «Книгу года»! Нужен второй тур\n\n'
        f'Голосуем до {_format_date(deadline_iso)}\n'
        f'{_survey_link()}'
    )


_ADMIN_STATUSES = ('administrator', 'creator')
_NOT_ADMIN_TEXT = 'Управлять премией могут только админы чата клуба.'


async def _is_club_admin(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Whether the sender is an admin of the club chat (TELEGRAM_CHAT_ID) —
    checked there wherever the command was sent from, a DM included."""
    if not _TELEGRAM_CHAT_ID or not update.effective_user:
        return False
    try:
        member = await context.bot.get_chat_member(_TELEGRAM_CHAT_ID, update.effective_user.id)
    except Exception:
        return False
    return member.status in _ADMIN_STATUSES


def _admin_only(handler):
    """The award's commands (/survey_start, /survey_remind, /finalize) all post
    to the club or change the survey's state — club admins only."""
    @functools.wraps(handler)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if not await _is_club_admin(update, context):
            await update.message.reply_text(_NOT_ADMIN_TEXT)
            return
        await handler(update, context)
    return wrapper


@_admin_only
async def surveyStart(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """/survey_start — club admins only: opens this year's survey (until then
    the site shows a "coming soon" stub and the api takes no answers), then
    posts the announcement with its image where the command was sent."""
    try:
        await api_client.open_survey()
        meta = await api_client.get_survey_meta()
    except Exception:
        await update.message.reply_text(_ERROR_TEXT)
        return

    with open(_OPEN_IMAGE, 'rb') as photo:
        await update.message.reply_photo(photo=photo, caption=_start_text(meta))


@_admin_only
async def surveyRemind(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    """/survey_remind — the deadline reminder, by hand (it also goes out on its own,
    see remindBeforeDeadline)."""
    try:
        meta = await api_client.get_survey_meta()
    except Exception:
        await update.message.reply_text(_ERROR_TEXT)
        return
    with open(_REMIND_IMAGE, 'rb') as photo:
        await update.message.reply_photo(photo=photo, caption=_remind_text(meta))


@_admin_only
async def finalizeSurvey(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    """/finalize — the next step of closing the award, whichever it is (via
    POST /api/bot/survey/finalize, same as finalize_survey.py): count the
    answers after the deadline, and later close the «Книга года» second round
    once its deadline passes. Safe to run any time — each run either does the
    next step or says where things stand."""
    try:
        result = await api_client.finalize_survey()
    except Exception:
        await update.message.reply_text(_ERROR_TEXT)
        return

    status = result['status']

    if status == 'still_open':
        await update.message.reply_text(
            f'Приём ответов ещё идёт — до {_format_day(result["deadline"])} включительно. '
            f'Итоги можно подвести после.'
        )
        return

    if status == 'pending_tiebreak':
        await update.message.reply_text(
            f'Второй тур за «Книгу года» ещё идёт — до {_format_date(result["tiebreak_deadline"])}. '
            f'После этого отправь /finalize ещё раз, чтобы его закрыть.'
        )
        return
    if status == 'tiebreak_tied':
        await update.message.reply_text(
            'Во втором туре снова ничья (или никто не проголосовал) — победителя автоматически не выбрать, '
            'нужно решить вручную в базе.'
        )
        return
    if status == 'finalized' and result['tiebreak_opened']:
        await update.message.reply_text(_tiebreak_invite_text(result['tiebreak_deadline']))
        return
    # finalized without a tie, the second round just closed (tiebreak_closed), or already_closed
    await update.message.reply_text(f'🎉 Итоги премии подведены!\n\n{_results_link()}')


async def _post_at(moment, post) -> None:
    """The survey's timers: `moment(meta)` says when, `post(meta)` what to send
    to the club chat. Stays quiet if there's no club chat, the survey has
    closed or never opened, or the moment had already passed at startup.
    The dates live in the api's `surveys` row and can be moved: on waking it
    rereads them and goes back to sleep if the moment moved later."""
    if not _TELEGRAM_CHAT_ID:
        return
    try:
        meta = await api_client.get_survey_meta()
    except Exception:
        return
    if meta['is_closed']:
        return
    when = moment(meta)
    while await sleep_until(when):
        try:
            meta = await api_client.get_survey_meta()
        except Exception:
            return
        if moment(meta) > when:
            when = moment(meta)
            continue
        if meta.get('opened_at'):
            await post(meta)
        return


async def announceDeadlineWhenReached(bot: Bot) -> None:
    """Fire-and-forget background task started once at process startup:
    sleeps until the survey's deadline, then posts to the club chat that
    submissions closed and /finalize is ready to run.

    A plain asyncio timer rather than PTB's JobQueue — this bot runs
    webhook-driven (see CLAUDE.md), never calling Application.start(), which
    is what actually starts JobQueue's scheduler; a bare asyncio.sleep needs
    nothing extra and just recomputes the remaining time on every restart.
    If the process happens to restart exactly after the deadline has already
    passed, this deliberately stays quiet instead of re-announcing — an admin
    can still run /finalize by hand regardless.
    """
    async def post(_meta: dict) -> None:
        await bot.send_message(
            chat_id=_TELEGRAM_CHAT_ID,
            text=(
                'Приём ответов на премию «Книга года» завершён!\n\n'
                'Когда будете готовы подвести итоги — отправьте /finalize.'
            ),
        )
    await _post_at(lambda meta: datetime.fromisoformat(meta['deadline']), post)


async def remindBeforeDeadline(bot: Bot) -> None:
    """Background task started once at process startup, like
    announceDeadlineWhenReached: sleeps until remind_at(deadline), then posts
    the reminder with its image to the club chat. A restart after that moment
    stays quiet (/survey_remind still works by hand)."""
    async def post(meta: dict) -> None:
        with open(_REMIND_IMAGE, 'rb') as photo:
            await bot.send_photo(chat_id=_TELEGRAM_CHAT_ID, photo=photo, caption=_remind_text(meta))
    await _post_at(lambda meta: remind_at(meta['deadline']), post)
