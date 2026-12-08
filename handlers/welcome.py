import html
import logging
import os
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import ContextTypes

import api_client
from handlers.common import app_button, book_label

logger = logging.getLogger(__name__)

_FRONTEND_URL = os.getenv('FRONTEND_URL', '').rstrip('/')
_RULES_URL = 'https://t.me/c/1562235079/35000'
_TELEGRAM_CHAT_ID = os.getenv('TELEGRAM_CHAT_ID', '')


_CHOOSING_LINE = '🗳 Сейчас клуб выбирает, что читать дальше! Смотри последние закрепы, чтобы найти голосование'


async def _club_status_line() -> str | None:
    # Приветствие важнее инфы о книге — если API лежит, просто пропускаем строку.
    try:
        status = await api_client.get_club_status()
    except Exception:
        logger.warning('Failed to fetch club status for welcome message', exc_info=True)
        return None
    if status['state'] == 'choosing':
        return _CHOOSING_LINE
    book = status['current_book']
    if status['state'] != 'reading' or not book:
        return None
    return f'📖 Сейчас клуб читает: {book_label(book, as_html=True)}'


async def welcomeNewMembers(update: Update, _: ContextTypes.DEFAULT_TYPE) -> None:
    # Бота могут добавить и в другие чаты — приветствуем только в клубном.
    if _TELEGRAM_CHAT_ID and str(update.effective_chat.id) != _TELEGRAM_CHAT_ID:
        return
    members = update.message.new_chat_members or []
    # Добавили только ботов — здороваться не с кем.
    if members and all(u.is_bot for u in members):
        return
    newcomers = [u for u in members if not u.is_bot]
    await update.message.reply_text(await welcomeText(newcomers), parse_mode=ParseMode.HTML, reply_markup=app_button())


async def welcomeText(newcomers: list) -> str:
    names = ', '.join(u.mention_html() for u in newcomers)
    greeting = '👋 Добро пожаловать в элитный книжный клуб 📚'
    lines = [f'Привет, {names}! {greeting}' if names else greeting]

    links = [f'📜 <a href="{_RULES_URL}">Правила клуба</a>']
    if _FRONTEND_URL:
        links.append(
            f'🌐 <a href="{html.escape(_FRONTEND_URL)}">Наш сайт</a> — '
            'чувствительные данные спрятаны за авторизацией, входи через Telegram 🔐'
        )
    lines.append('\n'.join(links))

    status_line = await _club_status_line()
    if status_line:
        lines.append(status_line)

    lines.append('Файлы для чтения, ссылки на аудиокниги смотри в последних закрепах 📌')
    lines.append('📱 У клуба есть приложение — кнопка под этим сообщением или /app в любой момент')
    lines.append('А чтобы узнать, что я умею, пиши /help 🪨')
    return '\n\n'.join(lines)
