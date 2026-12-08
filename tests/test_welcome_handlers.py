from unittest.mock import MagicMock, patch

import pytest

from tests.conftest import make_context, make_poll_update

READING = {
    'current_book': {'id': 2, 'title': 'Пикник на обочине', 'author_id': 11, 'author_name': 'Аркадий и Борис Стругацкие'},
    'state': 'reading',
}
CHOOSING = {**READING, 'state': 'choosing'}
UNKNOWN = {**READING, 'state': 'unknown'}


def _member(name: str = 'Алёна', is_bot: bool = False):
    user = MagicMock()
    user.is_bot = is_bot
    user.mention_html.return_value = f'<a href="tg://user?id=1">{name}</a>'
    return user


def _join_update(*members):
    update = make_poll_update()
    update.message.new_chat_members = list(members)
    return update


def _patch_api(status=READING):
    return patch('handlers.welcome.api_client.get_club_status', return_value=status)


# ---------------------------------------------------------------------------
# welcomeNewMembers
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_welcome_has_greeting_rules_book_and_pins():
    from handlers.welcome import welcomeNewMembers
    update = _join_update(_member('Алёна'))
    with _patch_api(), patch('handlers.welcome._TELEGRAM_CHAT_ID', ''), \
            patch('handlers.welcome._FRONTEND_URL', 'https://club.example'):
        await welcomeNewMembers(update, make_context())
    text = update.message.reply_text.call_args[0][0]
    assert 'Алёна' in text
    assert '<a href="https://t.me/c/1562235079/35000">Правила клуба</a>' in text
    assert '<a href="https://club.example">Наш сайт</a>' in text
    assert 'авторизацией' in text
    assert 'Сейчас клуб читает: «Пикник на обочине», Аркадий и Борис Стругацкие' in text
    assert 'закрепах' in text


@pytest.mark.asyncio
async def test_welcome_says_choosing_during_running_poll():
    from handlers.welcome import welcomeNewMembers
    update = _join_update(_member())
    with _patch_api(CHOOSING), patch('handlers.welcome._TELEGRAM_CHAT_ID', ''):
        await welcomeNewMembers(update, make_context())
    text = update.message.reply_text.call_args[0][0]
    assert 'Сейчас клуб читает' not in text
    assert 'Сейчас клуб выбирает, что читать дальше!' in text
    assert 'закрепах' in text


@pytest.mark.asyncio
async def test_welcome_says_nothing_about_books_when_state_is_unknown():
    from handlers.welcome import welcomeNewMembers
    update = _join_update(_member())
    with _patch_api(UNKNOWN), patch('handlers.welcome._TELEGRAM_CHAT_ID', ''):
        await welcomeNewMembers(update, make_context())
    text = update.message.reply_text.call_args[0][0]
    assert 'Сейчас клуб' not in text
    assert 'закрепах' in text


@pytest.mark.asyncio
async def test_welcome_still_sent_when_api_fails():
    from handlers.welcome import welcomeNewMembers
    update = _join_update(_member())
    with patch('handlers.welcome.api_client.get_club_status', side_effect=Exception('timeout')), \
            patch('handlers.welcome._TELEGRAM_CHAT_ID', ''):
        await welcomeNewMembers(update, make_context())
    text = update.message.reply_text.call_args[0][0]
    assert 'Привет' in text
    assert 'Сейчас клуб читает' not in text


@pytest.mark.asyncio
async def test_welcome_ignores_bots():
    from handlers.welcome import welcomeNewMembers
    update = _join_update(_member(is_bot=True))
    with patch('handlers.welcome._TELEGRAM_CHAT_ID', ''):
        await welcomeNewMembers(update, make_context())
    update.message.reply_text.assert_not_called()


@pytest.mark.asyncio
async def test_welcome_ignores_other_chats():
    from handlers.welcome import welcomeNewMembers
    update = _join_update(_member())
    with patch('handlers.welcome._TELEGRAM_CHAT_ID', '-100999'):
        await welcomeNewMembers(update, make_context())
    update.message.reply_text.assert_not_called()


@pytest.mark.asyncio
async def test_welcome_without_known_member_uses_plain_greeting():
    from handlers.welcome import welcomeNewMembers
    update = _join_update()
    with _patch_api(), patch('handlers.welcome._TELEGRAM_CHAT_ID', ''):
        await welcomeNewMembers(update, make_context())
    text = update.message.reply_text.call_args[0][0]
    assert text.startswith('👋 Добро пожаловать в элитный книжный клуб 📚')


@pytest.mark.asyncio
async def test_welcome_carries_the_app_button():
    from handlers.common import MINI_APP_URL
    from handlers.welcome import welcomeNewMembers
    update = _join_update(_member())
    with _patch_api(), patch('handlers.welcome._TELEGRAM_CHAT_ID', ''):
        await welcomeNewMembers(update, make_context())
    assert '/app' in update.message.reply_text.call_args[0][0]
    button = update.message.reply_text.call_args.kwargs['reply_markup'].inline_keyboard[0][0]
    assert (button.text, button.url) == ('Открыть приложение', MINI_APP_URL)


@pytest.mark.asyncio
async def test_app_and_help_commands_carry_the_app_button():
    from handlers.common import APP_TEXT, HELP_TEXT, MINI_APP_URL, appCommand, helpCommand
    for command, text in ((appCommand, APP_TEXT), (helpCommand, HELP_TEXT)):
        update = make_poll_update()
        await command(update, make_context())
        args, kwargs = update.message.reply_text.call_args
        assert args[0] == text
        assert kwargs['reply_markup'].inline_keyboard[0][0].url == MINI_APP_URL
    assert '/app' in HELP_TEXT
