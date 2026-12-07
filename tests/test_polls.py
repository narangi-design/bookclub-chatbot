import pytest
from unittest.mock import patch

from tests.conftest import make_context, make_poll_update
from tests.fixtures import poll_candidates

TWENTY_FOUR_HOURS = 86400


# ---------------------------------------------------------------------------
# /create_poll
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_create_poll_calls_api_client():
    """Кандидатов берёт из api: 12 книг."""
    from handlers.polls import createPoll

    context = make_context()
    with patch("handlers.polls.api_client.get_poll_candidates", return_value=poll_candidates) as mock_api:
        await createPoll(make_poll_update(), context)

    mock_api.assert_called_once_with(n=12)
    context.bot.send_poll.assert_called_once()


@pytest.mark.asyncio
async def test_create_poll_no_candidates():
    """Бэк вернул пустой список — сообщение вместо опроса."""
    from handlers.polls import createPoll

    context = make_context()
    update = make_poll_update()
    with patch("handlers.polls.api_client.get_poll_candidates", return_value=[]):
        await createPoll(update, context)

    context.bot.send_poll.assert_not_called()
    update.message.reply_text.assert_called_once()


async def _run_create_poll():
    from handlers.polls import createPoll

    context = make_context()
    with patch("handlers.polls.api_client.get_poll_candidates", return_value=poll_candidates), \
         patch("handlers.polls.api_client.create_poll", return_value={"ok": True, "poll_id": 1}):
        await createPoll(make_poll_update(), context)
    return context


# ---------------------------------------------------------------------------
# Формат опций
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_poll_option_format():
    """Опция форматируется как «Название», Автор — Участник."""
    context = await _run_create_poll()

    _, kwargs = context.bot.send_poll.call_args
    first_option = kwargs["options"][0]
    candidate = poll_candidates[0]

    assert f'«{candidate["title"]}»' in first_option
    assert candidate["author_name"] in first_option
    assert candidate["member_display_name"] in first_option


# ---------------------------------------------------------------------------
# Параметры опроса
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_poll_is_public():
    """Опрос публичный — is_anonymous=False."""
    context = await _run_create_poll()

    _, kwargs = context.bot.send_poll.call_args
    assert kwargs.get("is_anonymous") is False


@pytest.mark.asyncio
async def test_poll_allows_multiple_answers():
    """Опрос с мультивыбором — allows_multiple_answers=True."""
    context = await _run_create_poll()

    _, kwargs = context.bot.send_poll.call_args
    assert kwargs.get("allows_multiple_answers") is True


@pytest.mark.asyncio
async def test_poll_lasts_24_hours():
    """Опрос закрывается через 24 часа — open_period=86400."""
    context = await _run_create_poll()

    _, kwargs = context.bot.send_poll.call_args
    assert kwargs.get("open_period") == TWENTY_FOUR_HOURS
