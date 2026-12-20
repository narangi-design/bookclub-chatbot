import asyncio
import html
import os
from datetime import datetime, timezone

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes


def book_label(book: dict, *, as_html: bool = False) -> str:
    """«Название», Автор — how the bot names a book everywhere (lists,
    buttons, poll options, search, welcome). as_html escapes it for
    ParseMode.HTML messages."""
    esc = html.escape if as_html else str
    label = f'«{esc(book["title"])}»'
    if book.get('author_name'):
        label += f', {esc(book["author_name"])}'
    return label


async def sleep_until(when: datetime) -> bool:
    """Sleeps until `when`; False (without sleeping) if it has already passed.
    The bot's timers (survey reminder and deadline post, meeting reminder) are
    plain asyncio tasks built on this — see survey.py for why not JobQueue."""
    seconds = (when - datetime.now(timezone.utc)).total_seconds()
    if seconds <= 0:
        return False
    await asyncio.sleep(seconds)
    return True

# The Mini App's direct link (BotFather short name `app`). A plain URL button: web_app
# buttons don't work in groups, a t.me link opens the app anywhere.
MINI_APP_URL = os.getenv('MINI_APP_URL', 'https://t.me/EliteBookClubBot/app')


def app_button() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton('Открыть приложение', url=MINI_APP_URL)]])


APP_TEXT = (
    'Приложение клуба 🪨\n\n'
    'Прямо в Telegram: что читаем сейчас, когда встреча, добавить книгу с обложкой, '
    'порекомендовать что угодно и разобрать свои книги в очереди.'
)


HELP_TEXT = (
    'Привет, я камень элитного книжного клуба! Управляю списком книг и выбором следующей книги для чтения.\n\n'
    'Вот с чем я могу помочь:\n\n'
    '/app — открыть приложение клуба: книги, встреча, рекомендации — без команд\n'
    '/add — добавить книгу в список. Формат: Имя Фамилия — Название книги\n'
    '/remove — убрать свою книгу из списка\n'
    '/my_books — посмотреть свои книги в предложке\n'
    '/create_poll — начать голосование за следующую книгу\n'
    '/second_round — начать второй тур голосования при ничьей\n'
    '/results — подвести итоги голосования\n'
    '/choose — выбрать книгу без голосования: вне очереди или после ничьей (только админы)\n'
    '/meeting — назначить или перенести заседание: с датой и временем после команды или ответом на сообщение, где они есть\n'
    '/discussion — ответом на сообщение с записью — привязать запись к книге\n'
    '/cover — посмотреть, есть ли книжки без обложки, добавить обложку, если надо\n'
    '/search — найти книгу по названию или автору\n'
    '/recommend — ответом на сообщение — сохранить его в рекомендации на сайте\n'
    '/hello — поздороваться со мной (вашим камнем🪨)\n'
    '/help — прочитать это сообщение ещё раз\n\n'
    'Если что-то пошло не так — просто попробуй ещё раз. Или тегни админа. 🤓'
)


async def helpCommand(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(HELP_TEXT, reply_markup=app_button())


async def appCommand(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(APP_TEXT, reply_markup=app_button())


async def hello(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(f'Привет, {update.effective_user.name}')


async def myid(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    await update.message.reply_text(f'Твой Telegram ID: {update.effective_user.id}')
