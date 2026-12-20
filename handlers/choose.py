"""/choose — the club reads a book next without a poll (club admins only).

Two kinds, both told apart by the api, not here: a book out of a tie the
latest poll ended in and nothing settled is «выбор после ничьей» ('tiebreak'),
any other queued book «выбор вне очереди» ('decision'). Stateless like
/meeting: the book id rides in the buttons' callback_data —
`choose:<id>` (a book picked from a list → the confirmation),
`choose_ok:<id>` (confirmed → the api, then the announcement), `choose_no`.
"""
import logging
import os

import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

import api_client
from handlers.common import book_label
from handlers.polls import elected_text
from handlers.survey import _is_club_admin

logger = logging.getLogger(__name__)

_TELEGRAM_CHAT_ID = os.getenv('TELEGRAM_CHAT_ID', '')

CHOOSE = 'choose'
CHOOSE_OK = 'choose_ok'
CHOOSE_NO = 'choose_no'

# Telegram allows up to 100 buttons, but a long list is no way to pick a book
MAX_BUTTONS = 8

NOT_ADMIN_TEXT = 'Выбирать книгу без голосования могут только админы чата клуба.'
ERROR_TEXT = 'Не получилось — попробуй ещё раз или позови админа.'
CHOOSE_HELP = (
    'Напиши /choose и название книги из очереди — выберем её вне очереди, без голосования.\n'
    'Например: /choose дюна\n\n'
    'Если голосование закончилось ничьей, просто /choose — предложу книги из ничьей.'
)

HEADERS = {
    'decision': '📌 Выбор вне очереди!',
    'tiebreak': '⚖️ Выбор после ничьей!',
}
_RUNNING_POLL_NOTE = (
    '\n\n⚠️ Сейчас идёт голосование. После выбора оно уже ничего не решит: '
    'голоса через /results сохраню, но победителя не будет.'
)


def _cancel_row() -> list[InlineKeyboardButton]:
    return [InlineKeyboardButton('❌ Отмена', callback_data=CHOOSE_NO)]


def _book_buttons(books: list[dict]) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(book_label(b), callback_data=f'{CHOOSE}:{b["id"]}')] for b in books]
    return InlineKeyboardMarkup(rows + [_cancel_row()])


async def _confirmation(book_id: int, label: str) -> tuple[str, InlineKeyboardMarkup]:
    """«Читаем X вне очереди?» — or «после ничьей», as the api will count it.
    Warns when a poll is still open: its /results would elect its own winner."""
    try:
        tie = await api_client.get_unresolved_tie()
    except Exception:
        tie = None
    in_tie = bool(tie) and any(b['id'] == book_id for b in tie['books'])
    if in_tie:
        text = f'Разрешаем ничью: читаем {label}?'
    else:
        text = f'Читаем {label} вне очереди, без голосования?'
    try:
        if (await api_client.get_club_status()).get('state') == 'choosing':
            text += _RUNNING_POLL_NOTE
    except Exception:
        pass
    buttons = InlineKeyboardMarkup([[
        InlineKeyboardButton('✅ Да', callback_data=f'{CHOOSE_OK}:{book_id}'),
        *_cancel_row(),
    ]])
    return text, buttons


def _not_in_queue_text(found: list[dict]) -> str:
    """What to say when the search found books, but none of them queued."""
    book = found[0]
    if book['status'] == 'read':
        return f'{book_label(book)} уже прочитана — выбрать можно только книгу из очереди.'
    return f'{book_label(book)} убрали из очереди. Вернуть её можно через /add, а потом уже /choose.'


async def chooseBook(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await _is_club_admin(update, context):
        await update.message.reply_text(NOT_ADMIN_TEXT)
        return

    query = ' '.join(context.args).strip() if context.args else ''
    if not query:
        try:
            tie = await api_client.get_unresolved_tie()
        except Exception:
            await update.message.reply_text(ERROR_TEXT)
            return
        if not tie:
            await update.message.reply_text(CHOOSE_HELP)
            return
        await update.message.reply_text(
            'Последнее голосование закончилось ничьей. Какую книгу читаем?',
            reply_markup=_book_buttons(tie['books']),
        )
        return

    try:
        found = await api_client.lookup_books(query)
    except Exception:
        await update.message.reply_text(ERROR_TEXT)
        return
    queued = [b for b in found if b['status'] == 'to_read']
    if not queued:
        await update.message.reply_text(
            _not_in_queue_text(found) if found
            else 'Не нашёл такой книги 🤔 Добавить её в список можно через /add.'
        )
        return
    if len(queued) == 1:
        text, buttons = await _confirmation(queued[0]['id'], book_label(queued[0]))
        await update.message.reply_text(text, reply_markup=buttons)
        return
    more = f'\n\nПоказал первые {MAX_BUTTONS} — уточни запрос, если нужной нет.' if len(queued) > MAX_BUTTONS else ''
    await update.message.reply_text(f'Какую книгу выбираем?{more}', reply_markup=_book_buttons(queued[:MAX_BUTTONS]))


async def _admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """The buttons are visible to the whole chat — only an admin's tap counts."""
    if await _is_club_admin(update, context):
        return True
    await update.callback_query.answer(NOT_ADMIN_TEXT, show_alert=True)
    return False


def _label_of(query, callback_data: str) -> str | None:
    """The book's «Название», Автор off the tapped button itself — no extra api call."""
    for row in query.message.reply_markup.inline_keyboard if query.message.reply_markup else []:
        for button in row:
            if button.callback_data == callback_data:
                return button.text
    return None


async def pickChooseCallback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """A book tapped in the list → the same confirmation as a single match."""
    if not await _admin_callback(update, context):
        return
    query = update.callback_query
    await query.answer()
    book_id = int(query.data.split(':')[1])
    # the button's own text is the book's book_label()
    text, buttons = await _confirmation(book_id, _label_of(query, query.data) or 'эту книгу')
    await query.edit_message_text(text, reply_markup=buttons)


async def confirmChooseCallback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await _admin_callback(update, context):
        return
    query = update.callback_query
    # Removing the keyboard first doubles as a lock against a double tap
    try:
        await query.edit_message_reply_markup(reply_markup=None)
    except Exception:
        await query.answer()
        return
    await query.answer()

    book_id = int(query.data.split(':')[1])
    try:
        card = await api_client.choose_book(book_id)
    except httpx.HTTPStatusError as e:
        if e.response.status_code in (404, 409):
            await query.edit_message_text('Этой книги уже нет в очереди — может, её только что выбрали? Проверь /search.')
        else:
            await query.edit_message_text(ERROR_TEXT)
        return
    except Exception:
        await query.edit_message_text(ERROR_TEXT)
        return

    text = elected_text(HEADERS.get(card.get('method'), HEADERS['decision']), card)
    # The announcement is the club's news, wherever /choose was run (a DM included)
    here = query.message.chat.id
    chat_id = int(_TELEGRAM_CHAT_ID) if _TELEGRAM_CHAT_ID else here
    if chat_id == here:
        try:
            await query.message.delete()
        except Exception:
            logger.info('could not delete the /choose confirmation', exc_info=True)
    else:
        await query.edit_message_text('✅ Выбрано — анонс в чате клуба.')
    if card.get('cover_url'):
        try:
            await context.bot.send_photo(chat_id=chat_id, photo=card['cover_url'], caption=text)
            return
        except Exception:
            logger.warning('/choose: the cover photo failed, sending text', exc_info=True)
    try:
        await context.bot.send_message(chat_id=chat_id, text=text)
    except Exception:
        # the book is chosen either way — the site already shows it
        logger.warning('/choose announcement failed', exc_info=True)


async def cancelChooseCallback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not await _admin_callback(update, context):
        return
    query = update.callback_query
    await query.answer()
    await query.edit_message_text('Ок, ничего не выбираем.')
