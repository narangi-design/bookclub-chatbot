from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from tests.conftest import make_context, make_poll_update

CARD = {
    'book_id': 6, 'book_title': 'Дюна', 'author_name': 'Фрэнк Герберт',
    'member_username': 'pavlik99', 'member_fullname': 'Павел',
    'added_at': '2024-05-01', 'cover_url': None, 'poll_appearances': 4,
}
DUNE = {'id': 6, 'title': 'Дюна', 'author_name': 'Фрэнк Герберт', 'status': 'to_read'}
TIE = {'poll_id': 110, 'books': [
    {'id': 4, 'title': 'Пикник на обочине', 'author_name': 'Стругацкие'},
    {'id': 6, 'title': 'Дюна', 'author_name': 'Фрэнк Герберт'},
]}


@pytest.fixture(autouse=True)
def _club_chat():
    with patch('handlers.survey._TELEGRAM_CHAT_ID', '-100123456'), \
         patch('handlers.choose._TELEGRAM_CHAT_ID', '-100123456'):
        yield


def _context(status='administrator', args=None):
    context = make_context()
    context.args = args or []
    context.bot.get_chat_member = AsyncMock(return_value=MagicMock(status=status))
    return context


def _api(tie=None, found=None, state='reading', choose=None):
    """Patches every api_client call the handlers make; returns the patchers' mocks."""
    return (
        patch('handlers.choose.api_client.get_unresolved_tie', new_callable=AsyncMock, return_value=tie),
        patch('handlers.choose.api_client.lookup_books', new_callable=AsyncMock, return_value=found or []),
        patch('handlers.choose.api_client.get_club_status', new_callable=AsyncMock, return_value={'state': state}),
        patch('handlers.choose.api_client.choose_book', new_callable=AsyncMock, return_value=choose),
    )


def _callback_update(data: str, buttons: list[tuple[str, str]] = ()):
    update = make_poll_update()
    query = MagicMock()
    query.data = data
    query.answer = AsyncMock()
    query.edit_message_text = AsyncMock()
    query.edit_message_reply_markup = AsyncMock()
    query.message.chat.id = -100123456
    query.message.delete = AsyncMock()
    query.message.reply_markup.inline_keyboard = [[MagicMock(text=t, callback_data=d)] for t, d in buttons]
    update.callback_query = query
    return update


def _callbacks(markup) -> list[str]:
    return [b.callback_data for row in markup.inline_keyboard for b in row]


# --- /choose ---

@pytest.mark.asyncio
async def test_choose_refuses_non_admins_without_touching_the_api():
    from handlers.choose import chooseBook
    update = make_poll_update()
    tie, lookup, status, choose = _api()
    with tie as t, lookup as lk, status, choose:
        await chooseBook(update, _context(status='member', args=['дюна']))
    assert 'только админы' in update.message.reply_text.call_args.args[0]
    t.assert_not_called()
    lk.assert_not_called()


@pytest.mark.asyncio
async def test_choose_without_title_and_without_tie_explains_itself():
    from handlers.choose import chooseBook, CHOOSE_HELP
    update = make_poll_update()
    tie, lookup, status, choose = _api()
    with tie, lookup, status, choose:
        await chooseBook(update, _context())
    assert update.message.reply_text.call_args.args[0] == CHOOSE_HELP


@pytest.mark.asyncio
async def test_choose_without_title_offers_the_tied_books():
    from handlers.choose import chooseBook
    update = make_poll_update()
    tie, lookup, status, choose = _api(tie=TIE)
    with tie, lookup, status, choose:
        await chooseBook(update, _context())
    call = update.message.reply_text.call_args
    assert 'ничьей' in call.args[0]
    assert _callbacks(call.kwargs['reply_markup']) == ['choose:4', 'choose:6', 'choose_no']


@pytest.mark.asyncio
async def test_choose_single_match_asks_to_confirm_out_of_turn():
    from handlers.choose import chooseBook
    update = make_poll_update()
    tie, lookup, status, choose = _api(found=[DUNE])
    with tie, lookup, status, choose:
        await chooseBook(update, _context(args=['дюна']))
    call = update.message.reply_text.call_args
    assert call.args[0] == 'Читаем «Дюна», Фрэнк Герберт вне очереди, без голосования?'
    assert _callbacks(call.kwargs['reply_markup']) == ['choose_ok:6', 'choose_no']


@pytest.mark.asyncio
async def test_choose_a_tied_book_is_confirmed_as_settling_the_tie():
    from handlers.choose import chooseBook
    update = make_poll_update()
    tie, lookup, status, choose = _api(tie=TIE, found=[DUNE])
    with tie, lookup, status, choose:
        await chooseBook(update, _context(args=['дюна']))
    assert update.message.reply_text.call_args.args[0].startswith('Разрешаем ничью: читаем «Дюна»')


@pytest.mark.asyncio
async def test_choose_warns_while_a_poll_is_running():
    from handlers.choose import chooseBook
    update = make_poll_update()
    tie, lookup, status, choose = _api(found=[DUNE], state='choosing')
    with tie, lookup, status, choose:
        await chooseBook(update, _context(args=['дюна']))
    assert 'идёт голосование' in update.message.reply_text.call_args.args[0]


@pytest.mark.asyncio
async def test_choose_several_matches_lists_only_queued_books():
    from handlers.choose import chooseBook
    update = make_poll_update()
    found = [DUNE, {**DUNE, 'id': 7, 'title': 'Мессия Дюны'}, {**DUNE, 'id': 8, 'title': 'Дети Дюны', 'status': 'read'}]
    tie, lookup, status, choose = _api(found=found)
    with tie, lookup, status, choose:
        await chooseBook(update, _context(args=['дюна']))
    assert _callbacks(update.message.reply_text.call_args.kwargs['reply_markup']) == ['choose:6', 'choose:7', 'choose_no']


@pytest.mark.parametrize('status, expected', [('read', 'уже прочитана'), ('removed', '/add')])
@pytest.mark.asyncio
async def test_choose_explains_a_book_that_is_not_queued(status, expected):
    from handlers.choose import chooseBook
    update = make_poll_update()
    tie, lookup, st, choose = _api(found=[{**DUNE, 'status': status}])
    with tie, lookup, st, choose:
        await chooseBook(update, _context(args=['дюна']))
    assert expected in update.message.reply_text.call_args.args[0]


@pytest.mark.asyncio
async def test_choose_nothing_found():
    from handlers.choose import chooseBook
    update = make_poll_update()
    tie, lookup, status, choose = _api()
    with tie, lookup, status, choose:
        await chooseBook(update, _context(args=['несуществующая']))
    assert 'Не нашёл' in update.message.reply_text.call_args.args[0]


# --- buttons ---

@pytest.mark.asyncio
async def test_picking_a_book_from_the_list_turns_into_its_confirmation():
    from handlers.choose import pickChooseCallback
    update = _callback_update('choose:6', [('«Дюна», Фрэнк Герберт', 'choose:6')])
    tie, lookup, status, choose = _api()
    with tie, lookup, status, choose:
        await pickChooseCallback(update, _context())
    call = update.callback_query.edit_message_text.call_args
    assert call.args[0] == 'Читаем «Дюна», Фрэнк Герберт вне очереди, без голосования?'
    assert _callbacks(call.kwargs['reply_markup']) == ['choose_ok:6', 'choose_no']


@pytest.mark.asyncio
async def test_a_non_admin_tap_is_refused_with_an_alert():
    from handlers.choose import confirmChooseCallback
    update = _callback_update('choose_ok:6')
    tie, lookup, status, choose = _api(choose={**CARD, 'method': 'decision'})
    with tie, lookup, status, choose as ch:
        await confirmChooseCallback(update, _context(status='member'))
    ch.assert_not_called()
    assert update.callback_query.answer.call_args.kwargs.get('show_alert') is True


@pytest.mark.parametrize('method, header', [('decision', '📌 Выбор вне очереди!'), ('tiebreak', '⚖️ Выбор после ничьей!')])
@pytest.mark.asyncio
async def test_confirming_chooses_and_announces(method, header):
    from handlers.choose import confirmChooseCallback
    update = _callback_update('choose_ok:6')
    context = _context()
    tie, lookup, status, choose = _api(choose={**CARD, 'method': method})
    with tie, lookup, status, choose as ch:
        await confirmChooseCallback(update, context)
    ch.assert_awaited_once_with(6)
    update.callback_query.message.delete.assert_awaited_once()
    text = context.bot.send_message.call_args.kwargs['text']
    assert text.startswith(header)
    assert '«Дюна», Фрэнк Герберт' in text
    assert '@pavlik99' in text
    assert 'голосов' not in text.split('\n')[-1]


@pytest.mark.asyncio
async def test_confirming_in_a_dm_announces_in_the_club_chat():
    from handlers.choose import confirmChooseCallback
    update = _callback_update('choose_ok:6')
    update.callback_query.message.chat.id = 111001  # the admin's DM with the bot
    context = _context()
    tie, lookup, status, choose = _api(choose={**CARD, 'method': 'decision'})
    with tie, lookup, status, choose:
        await confirmChooseCallback(update, context)
    assert context.bot.send_message.call_args.kwargs['chat_id'] == -100123456
    update.callback_query.message.delete.assert_not_called()
    assert 'чате клуба' in update.callback_query.edit_message_text.call_args.args[0]


@pytest.mark.asyncio
async def test_confirming_with_a_cover_sends_a_photo():
    from handlers.choose import confirmChooseCallback
    update = _callback_update('choose_ok:6')
    context = _context()
    tie, lookup, status, choose = _api(choose={**CARD, 'method': 'decision', 'cover_url': 'https://x/6.webp'})
    with tie, lookup, status, choose:
        await confirmChooseCallback(update, context)
    assert context.bot.send_photo.call_args.kwargs['photo'] == 'https://x/6.webp'
    context.bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_a_double_tap_stops_at_the_removed_keyboard():
    from handlers.choose import confirmChooseCallback
    update = _callback_update('choose_ok:6')
    update.callback_query.edit_message_reply_markup.side_effect = Exception('message is not modified')
    tie, lookup, status, choose = _api(choose={**CARD, 'method': 'decision'})
    with tie, lookup, status, choose as ch:
        await confirmChooseCallback(update, _context())
    ch.assert_not_called()


@pytest.mark.asyncio
async def test_confirming_a_book_that_left_the_queue():
    from handlers.choose import confirmChooseCallback
    update = _callback_update('choose_ok:6')
    conflict = httpx.HTTPStatusError('409', request=MagicMock(), response=MagicMock(status_code=409))
    tie, lookup, status, choose = _api()
    with tie, lookup, status, choose as ch:
        ch.side_effect = conflict
        await confirmChooseCallback(update, _context())
    assert 'уже нет в очереди' in update.callback_query.edit_message_text.call_args.args[0]


@pytest.mark.asyncio
async def test_cancel():
    from handlers.choose import cancelChooseCallback
    update = _callback_update('choose_no')
    await cancelChooseCallback(update, _context())
    assert 'ничего не выбираем' in update.callback_query.edit_message_text.call_args.args[0]
