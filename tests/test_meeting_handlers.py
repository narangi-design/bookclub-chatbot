import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import handlers.meetings as mt
from handlers.meeting_time import format_meeting_time

CHAT_ID = -1001234
BOT_ID = 4242
ZOOM = 'https://zoom.us/j/42?pwd=x'
CLUB_STATUS = {
    'current_book': {'id': 2, 'title': 'Мастер и Маргарита', 'author_id': 1, 'author_name': 'Михаил Булгаков'},
    'state': 'reading',
}
BOOK_LINE = '📖 «Мастер и Маргарита» — Михаил Булгаков'


def make_message(text=None, caption=None):
    m = MagicMock()
    m.text = text
    m.caption = caption
    return m


def make_update(reply=None):
    update = MagicMock()
    update.effective_chat.id = CHAT_ID
    update.message.reply_text = AsyncMock()
    update.message.reply_to_message = reply
    return update


def make_bot(pinned=None):
    bot = AsyncMock()
    bot.id = BOT_ID
    bot.get_chat.return_value = MagicMock(pinned_message=pinned)
    bot.send_message.return_value = MagicMock(message_id=555)
    return bot


def make_context(args=(), bot=None):
    context = MagicMock()
    context.args = list(args)
    context.bot = bot or make_bot()
    return context


def future(days=3):
    return (datetime.now(timezone.utc) + timedelta(days=days)).replace(second=0, microsecond=0)


def announcement(starts_at, from_id=BOT_ID, message_id=111):
    m = MagicMock()
    m.message_id = message_id
    m.from_user.id = from_id
    m.date = datetime.now(timezone.utc)
    m.text = f'📚 Назначено заседание клуба!\n\n{BOOK_LINE}\n🗓 {format_meeting_time(starts_at)}\n🔗 {ZOOM}'
    return m


def make_query(starts_at, text=f'Назначаем заседание?\n\n{BOOK_LINE}\n🗓 …'):
    update = make_update()
    query = MagicMock()
    query.data = f'{mt.MEETING_OK}:{int(starts_at.timestamp())}'
    query.message.text = text
    query.message.chat.id = CHAT_ID
    query.answer = AsyncMock()
    query.edit_message_reply_markup = AsyncMock()
    query.edit_message_text = AsyncMock()
    query.delete_message = AsyncMock()
    update.callback_query = query
    return update, query


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setattr(mt, '_TELEGRAM_CHAT_ID', str(CHAT_ID))
    monkeypatch.setattr(mt, '_ZOOM_URL', ZOOM)


@pytest.fixture(autouse=True)
def saved():
    """Never let a test reach the real api (on this host it's prod)."""
    with patch('handlers.meetings.api_client.save_meeting', AsyncMock()) as save:
        yield save


@pytest.fixture(autouse=True)
def latest():
    """The api's last saved announcement — none by default, so the pinned message is the fallback."""
    with patch('handlers.meetings.api_client.get_latest_meeting', AsyncMock(return_value=None)) as get:
        yield get


def saved_meeting(starts_at, message_id=90, chat_id=CHAT_ID):
    announced = datetime.now(timezone.utc) - timedelta(days=1)
    return {'starts_at': starts_at.isoformat(), 'chat_id': chat_id, 'message_id': message_id,
            'created_at': announced.isoformat()}


@pytest.fixture
def armed():
    """Capture _arm_reminder calls instead of starting real sleeping tasks."""
    with patch('handlers.meetings._arm_reminder', MagicMock(return_value=True)) as arm:
        yield arm


def question_from_bot(text):
    m = make_message(text=text)
    m.from_user.id = BOT_ID
    return m


def reply_with(text, to):
    update = make_update(reply=to)
    update.message.text = text
    return update


def last_reply(update):
    return update.message.reply_text.call_args[0][0]


@pytest.fixture
def library():
    with patch('handlers.meetings.api_client.get_club_status', AsyncMock(return_value=CLUB_STATUS)):
        yield


class TestScheduleMeeting:
    @pytest.mark.asyncio
    async def test_no_input_asks_when(self):
        update = make_update()
        await mt.scheduleMeeting(update, make_context())
        text = last_reply(update)
        assert text.startswith('🤔 Когда заседание?')
        assert '🗓 Дата: —' in text and '🕖 Время: —' in text
        assert mt._REPLY_MARKER in text

    @pytest.mark.asyncio
    async def test_missing_time_shows_understood_date(self):
        update = make_update()
        with patch('handlers.meetings.api_client.get_club_status', AsyncMock()) as get_club_status:
            await mt.scheduleMeeting(update, make_context(['в', 'субботу']))
        get_club_status.assert_not_called()
        text = last_reply(update)
        assert text.startswith('🤔 Не хватает времени.')
        assert '🗓 Дата: суббота, ' in text and '🕖 Время: —' in text

    @pytest.mark.asyncio
    async def test_invalid_date_is_shown(self):
        update = make_update()
        await mt.scheduleMeeting(update, make_context(['31.02', '19:00']))
        text = last_reply(update)
        assert '🗓 Дата: 31.02 ❌' in text and '🕖 Время: 19:00' in text

    @pytest.mark.asyncio
    async def test_reply_asks_for_confirmation_with_current_book(self, library):
        update = make_update(reply=make_message(text='Собираемся в субботу в 19:00!'))
        await mt.scheduleMeeting(update, make_context())
        text = last_reply(update)
        assert BOOK_LINE in text
        assert 'суббота' in text and '19:00 (мск)' in text
        ok = update.message.reply_text.call_args.kwargs['reply_markup'].inline_keyboard[0][0].callback_data
        prefix, ts = ok.split(':')
        assert prefix == mt.MEETING_OK
        assert datetime.fromtimestamp(int(ts), timezone.utc).weekday() == 5

    @pytest.mark.asyncio
    async def test_args_fill_in_what_the_replied_message_lacks(self, library):
        update = make_update(reply=make_message(text='давайте в субботу?'))
        await mt.scheduleMeeting(update, make_context(['в', 'восемь']))
        assert 'суббота' in last_reply(update) and '20:00 (мск)' in last_reply(update)

    @pytest.mark.asyncio
    async def test_args_override_reply_and_book_failure_is_tolerated(self):
        update = make_update(reply=make_message(text='в субботу в 19:00'))
        with patch('handlers.meetings.api_client.get_club_status', AsyncMock(side_effect=Exception)):
            await mt.scheduleMeeting(update, make_context(['в', 'воскресенье', 'в', '20:00']))
        text = last_reply(update)
        assert 'воскресенье' in text and '20:00' in text
        assert '📖' not in text


class TestConversation:
    @pytest.mark.asyncio
    async def test_reply_fills_missing_time(self, library):
        q = make_update()
        await mt.scheduleMeeting(q, make_context(['в', 'субботу']))
        update = reply_with('в восемь вечера', question_from_bot(last_reply(q)))
        await mt.answerMeetingQuestion(update, make_context())
        text = last_reply(update)
        assert text.startswith('Назначаем заседание?')
        assert 'суббота' in text and '20:00 (мск)' in text

    @pytest.mark.asyncio
    async def test_reply_can_still_be_incomplete(self):
        q = make_update()
        await mt.scheduleMeeting(q, make_context())
        update = reply_with('в 19', question_from_bot(last_reply(q)))
        await mt.answerMeetingQuestion(update, make_context())
        text = last_reply(update)
        assert text.startswith('🤔 Не хватает даты.') and '🕖 Время: 19:00' in text

    @pytest.mark.asyncio
    async def test_shown_morning_time_is_not_shifted_again(self, library):
        q = make_update()
        await mt.scheduleMeeting(q, make_context(['в', '11', 'утра']))
        assert '🕖 Время: 11:00' in last_reply(q)
        update = reply_with('завтра', question_from_bot(last_reply(q)))
        await mt.answerMeetingQuestion(update, make_context())
        assert '11:00 (мск)' in last_reply(update)

    @pytest.mark.asyncio
    async def test_command_as_reply_to_question_uses_shown_parts(self, library):
        q = make_update()
        await mt.scheduleMeeting(q, make_context(['в', 'субботу']))
        # the question's own examples («в 19:00») must not be picked up
        update = make_update(reply=question_from_bot(last_reply(q)))
        await mt.scheduleMeeting(update, make_context(['в', '20:30']))
        assert '20:30 (мск)' in last_reply(update)

    @pytest.mark.asyncio
    async def test_replies_to_other_messages_are_ignored(self):
        not_ours = make_message(text=f'{mt._REPLY_MARKER} чем-нибудь')
        not_ours.from_user.id = 1
        for target in (not_ours, question_from_bot('📚 Назначено заседание клуба!')):
            update = reply_with('в 20:00', target)
            await mt.answerMeetingQuestion(update, make_context())
            update.message.reply_text.assert_not_called()

    @pytest.mark.asyncio
    async def test_no_button_turns_confirmation_into_question(self, library):
        q = make_update()
        await mt.scheduleMeeting(q, make_context(['14.12', 'в', '19:00']))
        update, query = make_query(future())
        query.message.text = last_reply(q)
        query.message.date = datetime.now(timezone.utc)
        await mt.cancelMeetingDraftCallback(update, make_context())
        edited = query.edit_message_text.call_args[0][0]
        assert edited.startswith('✏️ Что поправить?')
        assert '14 декабря' in edited and '🕖 Время: 19:00' in edited
        # ...and replying with just a new time keeps the date
        update = reply_with('в 20:00', question_from_bot(edited))
        await mt.answerMeetingQuestion(update, make_context())
        assert '14 декабря' in last_reply(update) and '20:00 (мск)' in last_reply(update)


class TestConfirmMeeting:
    @pytest.mark.asyncio
    async def test_new_meeting_announced_pinned_reminder_armed(self, armed):
        starts_at = future()
        update, query = make_query(starts_at)
        bot = make_bot()
        await mt.confirmMeetingCallback(update, make_context(bot=bot))

        sent = bot.send_message.call_args.kwargs
        assert sent['chat_id'] == CHAT_ID
        assert sent['text'].startswith('📚 Назначено заседание клуба!')
        assert BOOK_LINE in sent['text'] and f'🔗 {ZOOM}' in sent['text']
        assert 'Напомню за час' in sent['text']
        bot.pin_chat_message.assert_awaited_once_with(chat_id=CHAT_ID, message_id=555, disable_notification=False)
        bot.unpin_chat_message.assert_not_called()
        args = armed.call_args.args
        assert args[:4] == (bot, CHAT_ID, 555, starts_at) and args[5] == BOOK_LINE
        assert abs((args[4] - datetime.now(timezone.utc)).total_seconds()) < 5
        query.delete_message.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_meeting_saved_to_api(self, armed, saved):
        starts_at = future()
        update, query = make_query(starts_at)
        await mt.confirmMeetingCallback(update, make_context(bot=make_bot()))
        saved.assert_awaited_once_with(starts_at.isoformat(), CHAT_ID, 555)

    @pytest.mark.asyncio
    async def test_api_failure_does_not_spoil_the_announcement(self, armed, saved):
        saved.side_effect = Exception('api down')
        update, query = make_query(future())
        bot = make_bot()
        await mt.confirmMeetingCallback(update, make_context(bot=bot))
        bot.pin_chat_message.assert_awaited_once()
        query.delete_message.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_failed_announcement_is_not_saved(self, armed, saved):
        update, query = make_query(future())
        bot = make_bot()
        bot.send_message.side_effect = Exception
        await mt.confirmMeetingCallback(update, make_context(bot=bot))
        saved.assert_not_called()

    @pytest.mark.asyncio
    async def test_reschedule_unpins_old_and_says_so(self, armed):
        old, new = future(2), future(4)
        update, query = make_query(new)
        bot = make_bot(pinned=announcement(old))
        await mt.confirmMeetingCallback(update, make_context(bot=bot))
        bot.unpin_chat_message.assert_awaited_once_with(chat_id=CHAT_ID, message_id=111)
        text = bot.send_message.call_args.kwargs['text']
        assert text.startswith('⚠️ Заседание перенесено!')
        assert f'(было: {format_meeting_time(old)})' in text

    @pytest.mark.asyncio
    async def test_reschedule_found_in_the_api_under_someone_elses_pin(self, armed, latest):
        # the club pinned a poll over the announcement — the bot still finds its own
        old, new = future(2), future(4)
        latest.return_value = saved_meeting(old, message_id=90)
        update, query = make_query(new)
        bot = make_bot(pinned=announcement(future(9), from_id=1, message_id=200))
        await mt.confirmMeetingCallback(update, make_context(bot=bot))
        bot.unpin_chat_message.assert_awaited_once_with(chat_id=CHAT_ID, message_id=90)
        text = bot.send_message.call_args.kwargs['text']
        assert text.startswith('⚠️ Заседание перенесено!') and f'(было: {format_meeting_time(old)})' in text

    @pytest.mark.asyncio
    async def test_the_later_of_api_copy_and_own_pin_wins(self, armed, latest):
        latest.return_value = saved_meeting(future(1), message_id=90)
        update, query = make_query(future(5))
        bot = make_bot(pinned=announcement(future(3), message_id=111))  # an unsaved later one
        await mt.confirmMeetingCallback(update, make_context(bot=bot))
        bot.unpin_chat_message.assert_awaited_once_with(chat_id=CHAT_ID, message_id=111)

    @pytest.mark.asyncio
    async def test_api_down_falls_back_to_the_pin(self, armed, latest):
        latest.side_effect = Exception('api down')
        update, query = make_query(future(4))
        bot = make_bot(pinned=announcement(future(2)))
        await mt.confirmMeetingCallback(update, make_context(bot=bot))
        bot.unpin_chat_message.assert_awaited_once_with(chat_id=CHAT_ID, message_id=111)
        assert bot.send_message.call_args.kwargs['text'].startswith('⚠️ Заседание перенесено!')

    @pytest.mark.asyncio
    async def test_past_pinned_announcement_is_unpinned_but_not_a_reschedule(self, armed):
        update, query = make_query(future())
        bot = make_bot(pinned=announcement(future(-7)))
        await mt.confirmMeetingCallback(update, make_context(bot=bot))
        bot.unpin_chat_message.assert_awaited_once()
        assert bot.send_message.call_args.kwargs['text'].startswith('📚 Назначено')

    @pytest.mark.asyncio
    async def test_someone_elses_pin_is_left_alone(self, armed):
        update, query = make_query(future())
        bot = make_bot(pinned=announcement(future(2), from_id=1))
        await mt.confirmMeetingCallback(update, make_context(bot=bot))
        bot.unpin_chat_message.assert_not_called()
        assert bot.send_message.call_args.kwargs['text'].startswith('📚 Назначено')

    @pytest.mark.asyncio
    @pytest.mark.parametrize('minutes', [30, 4 * 60 - 1])
    async def test_soon_meeting_has_no_reminder_promise(self, armed, minutes):
        update, query = make_query(datetime.now(timezone.utc) + timedelta(minutes=minutes))
        bot = make_bot()
        await mt.confirmMeetingCallback(update, make_context(bot=bot))
        assert 'Напомню' not in bot.send_message.call_args.kwargs['text']

    @pytest.mark.asyncio
    async def test_double_tap_does_nothing(self, armed):
        update, query = make_query(future())
        query.edit_message_reply_markup.side_effect = Exception('Message is not modified')
        bot = make_bot()
        await mt.confirmMeetingCallback(update, make_context(bot=bot))
        bot.send_message.assert_not_called()
        armed.assert_not_called()

    @pytest.mark.asyncio
    async def test_pin_failure_is_reported(self, armed):
        update, query = make_query(future())
        bot = make_bot()
        bot.pin_chat_message.side_effect = Exception('not enough rights')
        await mt.confirmMeetingCallback(update, make_context(bot=bot))
        query.delete_message.assert_not_called()
        assert 'закрепить не смог' in query.edit_message_text.call_args[0][0]

    @pytest.mark.asyncio
    async def test_past_time_rejected(self, armed):
        update, query = make_query(future(-1))
        bot = make_bot()
        await mt.confirmMeetingCallback(update, make_context(bot=bot))
        bot.send_message.assert_not_called()
        assert 'прошло' in query.edit_message_text.call_args[0][0]

    @pytest.mark.asyncio
    async def test_send_failure(self, armed):
        update, query = make_query(future())
        bot = make_bot()
        bot.send_message.side_effect = Exception
        await mt.confirmMeetingCallback(update, make_context(bot=bot))
        armed.assert_not_called()
        assert 'Не смог' in query.edit_message_text.call_args[0][0]


class TestReminder:
    @pytest.mark.asyncio
    async def test_restore_from_pinned_announcement(self, armed):
        starts_at = future(2)
        bot = make_bot(pinned=announcement(starts_at))
        await mt.restoreMeetingReminder(bot)
        pinned = bot.get_chat.return_value.pinned_message
        armed.assert_called_once_with(bot, CHAT_ID, 111, starts_at, pinned.date, BOOK_LINE)

    @pytest.mark.asyncio
    async def test_restore_from_the_api_under_someone_elses_pin(self, armed, latest, library):
        starts_at = future(2)
        latest.return_value = saved_meeting(starts_at, message_id=90)
        bot = make_bot(pinned=announcement(future(9), from_id=1, message_id=200))
        await mt.restoreMeetingReminder(bot)
        args = armed.call_args.args
        assert args[:4] == (bot, CHAT_ID, 90, starts_at)
        assert args[4] == datetime.fromisoformat(latest.return_value['created_at'])
        assert args[5] == BOOK_LINE  # from the current book, the api's copy has no text

    @pytest.mark.asyncio
    async def test_restore_ignores_foreign_pin(self, armed):
        await mt.restoreMeetingReminder(make_bot(pinned=announcement(future(2), from_id=1)))
        armed.assert_not_called()

    @pytest.mark.asyncio
    async def test_arm_skips_within_lead_and_replaces_previous(self, monkeypatch):
        monkeypatch.setattr(mt, '_reminder_task', None)
        bot = make_bot()
        now = datetime.now(timezone.utc)
        # announced 3h ahead → no reminder
        assert mt._arm_reminder(bot, CHAT_ID, 1, now + timedelta(hours=3), now, None) is False
        # announced days ago, restart 30 min before → reminder time has passed
        assert mt._arm_reminder(bot, CHAT_ID, 1, now + timedelta(minutes=30), now - timedelta(days=2), None) is False
        # announced days ago, restart 3h before → still reminds
        assert mt._arm_reminder(bot, CHAT_ID, 1, now + timedelta(hours=3), now - timedelta(days=2), None) is True
        first = mt._reminder_task
        assert mt._arm_reminder(bot, CHAT_ID, 2, future(2), now, None) is True
        await asyncio.sleep(0)
        assert first.cancelled()
        mt._reminder_task.cancel()

    @pytest.mark.asyncio
    async def test_reminder_replies_to_announcement(self):
        bot = make_bot()
        starts_at = datetime.now(timezone.utc) + timedelta(minutes=mt.REMINDER_LEAD_MINUTES)
        with patch('handlers.meetings.asyncio.sleep', AsyncMock()):
            await mt._send_reminder_at(bot, CHAT_ID, 111, starts_at, BOOK_LINE)
        kwargs = bot.send_message.call_args.kwargs
        assert kwargs['chat_id'] == CHAT_ID
        assert kwargs['reply_parameters'].message_id == 111
        assert kwargs['text'].startswith('⏰ Заседание через час!')
        assert BOOK_LINE in kwargs['text'] and ZOOM in kwargs['text']
