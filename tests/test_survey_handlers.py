from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from tests.conftest import make_context, make_poll_update

META = {'year': 2026, 'deadline': '2027-01-10T23:59:59+00:00', 'candidate_count': 12,
        'opened_at': '2026-12-05T12:00:00+00:00', 'is_closed': False}
META_CLOSED = {**META, 'is_closed': True}
META_MSK = {**META, 'deadline': '2027-01-08T23:59:59+03:00'}


# ---------------------------------------------------------------------------
# /survey_start
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _club_chat():
    with patch('handlers.survey._TELEGRAM_CHAT_ID', '-100123456'):
        yield


def _admin_context(status='administrator'):
    context = make_context()
    context.bot.get_chat_member = AsyncMock(return_value=MagicMock(status=status))
    return context


@pytest.mark.asyncio
async def test_survey_start_opens_survey_and_sends_image_with_deadline_and_link():
    from handlers.survey import surveyStart
    update = make_poll_update()
    update.message.reply_photo = AsyncMock()
    with patch('handlers.survey._TELEGRAM_CHAT_ID', '-100123456'), \
         patch('handlers.survey.api_client.open_survey', new_callable=AsyncMock) as open_survey, \
         patch('handlers.survey.api_client.get_survey_meta', return_value=META_MSK):
        await surveyStart(update, _admin_context())
    open_survey.assert_awaited_once()
    kwargs = update.message.reply_photo.call_args.kwargs
    assert kwargs['photo'].name.endswith('survey-open.png')
    assert '2026' in kwargs['caption']
    assert 'до 8 января' in kwargs['caption']
    assert '/survey' in kwargs['caption']


@pytest.mark.asyncio
async def test_survey_start_refuses_non_admins_and_keeps_survey_closed():
    from handlers.survey import surveyStart
    update = make_poll_update()
    with patch('handlers.survey._TELEGRAM_CHAT_ID', '-100123456'), \
         patch('handlers.survey.api_client.open_survey', new_callable=AsyncMock) as open_survey:
        await surveyStart(update, _admin_context(status='member'))
    open_survey.assert_not_awaited()
    assert 'админы' in update.message.reply_text.call_args[0][0]


@pytest.mark.asyncio
async def test_survey_remind_sends_image_with_deadline_and_link():
    from handlers.survey import surveyRemind
    update = make_poll_update()
    update.message.reply_photo = AsyncMock()
    with patch('handlers.survey.api_client.get_survey_meta', return_value=META_MSK):
        await surveyRemind(update, _admin_context())
    kwargs = update.message.reply_photo.call_args.kwargs
    assert kwargs['photo'].name.endswith('survey-remind.png')
    assert 'три дня' in kwargs['caption']
    assert 'до 8 января' in kwargs['caption']
    assert '/survey' in kwargs['caption']


def test_remind_at_is_noon_two_days_before_the_deadline_date():
    from handlers.survey import remind_at
    assert remind_at(META_MSK['deadline']).isoformat() == '2027-01-06T12:00:00+03:00'


def test_post_images_exist():
    from handlers.survey import _OPEN_IMAGE, _REMIND_IMAGE
    assert _OPEN_IMAGE.is_file() and _REMIND_IMAGE.is_file()


@pytest.mark.asyncio
async def test_survey_start_api_error():
    from handlers.survey import surveyStart
    update = make_poll_update()
    with patch('handlers.survey._TELEGRAM_CHAT_ID', '-100123456'), \
         patch('handlers.survey.api_client.open_survey', side_effect=Exception('timeout')):
        await surveyStart(update, _admin_context())
    text = update.message.reply_text.call_args[0][0]
    assert 'Не удалось' in text


# ---------------------------------------------------------------------------
# /finalize
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize('command', ['finalizeSurvey', 'surveyRemind'])
async def test_award_commands_refuse_non_admins(command):
    import handlers.survey as survey
    update = make_poll_update()
    with patch('handlers.survey.api_client.finalize_survey', new_callable=AsyncMock) as finalize, \
         patch('handlers.survey.api_client.get_survey_meta', new_callable=AsyncMock) as meta:
        await getattr(survey, command)(update, _admin_context(status='member'))
    finalize.assert_not_awaited()
    meta.assert_not_awaited()
    assert 'админы' in update.message.reply_text.call_args[0][0]


@pytest.mark.asyncio
async def test_finalize_before_deadline_says_answers_still_open():
    from handlers.survey import finalizeSurvey
    update = make_poll_update()
    result = {'status': 'still_open', 'deadline': '2027-01-08T23:59:59+03:00'}
    with patch('handlers.survey.api_client.finalize_survey', return_value=result):
        await finalizeSurvey(update, _admin_context())
    text = update.message.reply_text.call_args[0][0]
    assert 'до 8 января' in text
    assert 'подведены' not in text


@pytest.mark.asyncio
async def test_finalize_api_error():
    from handlers.survey import finalizeSurvey
    update = make_poll_update()
    with patch('handlers.survey.api_client.finalize_survey', side_effect=Exception('timeout')):
        await finalizeSurvey(update, _admin_context())
    text = update.message.reply_text.call_args[0][0]
    assert 'Не удалось' in text


@pytest.mark.asyncio
async def test_finalize_no_ties_announces_results():
    from handlers.survey import finalizeSurvey
    update = make_poll_update()
    result = {'status': 'finalized', 'total_voters': 15, 'books_counted': 10, 'tiebreak_opened': False, 'tiebreak_deadline': None}
    with patch('handlers.survey.api_client.finalize_survey', return_value=result):
        await finalizeSurvey(update, _admin_context())
    text = update.message.reply_text.call_args[0][0]
    assert 'подведены' in text
    assert '/survey/results' in text


@pytest.mark.asyncio
async def test_finalize_tie_invites_second_round():
    from handlers.survey import finalizeSurvey
    update = make_poll_update()
    result = {
        'status': 'finalized', 'total_voters': 15, 'books_counted': 10,
        'tiebreak_opened': True, 'tiebreak_deadline': '2027-01-12T23:59:59+00:00',
    }
    with patch('handlers.survey.api_client.finalize_survey', return_value=result):
        await finalizeSurvey(update, _admin_context())
    text = update.message.reply_text.call_args[0][0]
    assert 'Книгу года' in text
    assert '12.01.2027' in text
    assert '/survey' in text
    assert '/survey/results' not in text


@pytest.mark.asyncio
async def test_finalize_already_closed_announces_results():
    # Someone ran /finalize a second time after it was already computed.
    from handlers.survey import finalizeSurvey
    update = make_poll_update()
    with patch('handlers.survey.api_client.finalize_survey', return_value={'status': 'already_closed'}):
        await finalizeSurvey(update, _admin_context())
    text = update.message.reply_text.call_args[0][0]
    assert 'подведены' in text
    assert '/survey/results' in text


@pytest.mark.asyncio
async def test_finalize_pending_tiebreak_says_when_to_come_back():
    # Called again while the second round from an earlier /finalize is still open.
    from handlers.survey import finalizeSurvey
    update = make_poll_update()
    result = {'status': 'pending_tiebreak', 'tiebreak_deadline': '2027-01-12T23:59:59+00:00'}
    with patch('handlers.survey.api_client.finalize_survey', return_value=result):
        await finalizeSurvey(update, _admin_context())
    text = update.message.reply_text.call_args[0][0]
    assert 'Второй тур' in text
    assert '12.01.2027' in text
    assert '/finalize' in text


@pytest.mark.asyncio
async def test_finalize_closes_second_round_and_announces_results():
    from handlers.survey import finalizeSurvey
    update = make_poll_update()
    with patch('handlers.survey.api_client.finalize_survey',
               return_value={'status': 'tiebreak_closed', 'winner_book_id': 6}):
        await finalizeSurvey(update, _admin_context())
    text = update.message.reply_text.call_args[0][0]
    assert 'подведены' in text
    assert '/survey/results' in text


@pytest.mark.asyncio
async def test_finalize_second_round_tied_again():
    from handlers.survey import finalizeSurvey
    update = make_poll_update()
    with patch('handlers.survey.api_client.finalize_survey',
               return_value={'status': 'tiebreak_tied', 'leader_book_ids': [4, 6]}):
        await finalizeSurvey(update, _admin_context())
    text = update.message.reply_text.call_args[0][0]
    assert 'снова ничья' in text
    assert 'подведены' not in text


# ---------------------------------------------------------------------------
# announceDeadlineWhenReached
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_announce_deadline_no_chat_id_configured():
    from handlers.survey import announceDeadlineWhenReached
    bot = MagicMock(send_message=AsyncMock())
    with patch('handlers.survey._TELEGRAM_CHAT_ID', ''):
        await announceDeadlineWhenReached(bot)
    bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_announce_deadline_already_closed_stays_quiet():
    # Process started after the deadline already passed — don't spam on restart.
    from handlers.survey import announceDeadlineWhenReached
    bot = MagicMock(send_message=AsyncMock())
    with patch('handlers.survey._TELEGRAM_CHAT_ID', '-100123'), \
         patch('handlers.survey.api_client.get_survey_meta', return_value=META_CLOSED):
        await announceDeadlineWhenReached(bot)
    bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_announce_deadline_meta_error_stays_quiet():
    from handlers.survey import announceDeadlineWhenReached
    bot = MagicMock(send_message=AsyncMock())
    with patch('handlers.survey._TELEGRAM_CHAT_ID', '-100123'), \
         patch('handlers.survey.api_client.get_survey_meta', side_effect=Exception('timeout')):
        await announceDeadlineWhenReached(bot)
    bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_announce_deadline_sleeps_then_announces():
    from datetime import datetime, timedelta, timezone
    from handlers.survey import announceDeadlineWhenReached
    bot = MagicMock(send_message=AsyncMock())
    future_deadline = (datetime.now(timezone.utc) + timedelta(seconds=30)).isoformat()
    meta = {**META, 'deadline': future_deadline}
    with patch('handlers.survey._TELEGRAM_CHAT_ID', '-100123'), \
         patch('handlers.survey.api_client.get_survey_meta', return_value=meta), \
         patch('handlers.common.asyncio.sleep', new_callable=AsyncMock) as mock_sleep:
        await announceDeadlineWhenReached(bot)
    mock_sleep.assert_called_once()
    assert 0 < mock_sleep.call_args[0][0] <= 30
    bot.send_message.assert_called_once()
    assert bot.send_message.call_args.kwargs['chat_id'] == '-100123'
    assert 'finalize' in bot.send_message.call_args.kwargs['text'].lower()


@pytest.mark.asyncio
async def test_announce_deadline_unopened_survey_stays_quiet():
    # nobody ran /survey_start: no closing post when the deadline passes
    from datetime import datetime, timedelta, timezone
    from handlers.survey import announceDeadlineWhenReached
    bot = MagicMock(send_message=AsyncMock())
    future_deadline = (datetime.now(timezone.utc) + timedelta(seconds=30)).isoformat()
    meta = {**META, 'deadline': future_deadline, 'opened_at': None}
    with patch('handlers.survey._TELEGRAM_CHAT_ID', '-100123'), \
         patch('handlers.survey.api_client.get_survey_meta', return_value=meta), \
         patch('handlers.common.asyncio.sleep', new_callable=AsyncMock):
        await announceDeadlineWhenReached(bot)
    bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_announce_deadline_already_past_at_startup_skips():
    # is_closed is False but the deadline timestamp itself is already behind
    # now() — a defensive edge case, shouldn't sleep a negative duration.
    from datetime import datetime, timedelta, timezone
    from handlers.survey import announceDeadlineWhenReached
    bot = MagicMock(send_message=AsyncMock())
    past_deadline = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
    meta = {**META, 'deadline': past_deadline, 'is_closed': False}
    with patch('handlers.survey._TELEGRAM_CHAT_ID', '-100123'), \
         patch('handlers.survey.api_client.get_survey_meta', return_value=meta), \
         patch('handlers.common.asyncio.sleep', new_callable=AsyncMock) as mock_sleep:
        await announceDeadlineWhenReached(bot)
    mock_sleep.assert_not_called()
    bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_announce_deadline_moved_later_sleeps_again():
    # the deadline was moved later while the bot slept: no early post, it waits for the new one
    from datetime import datetime, timedelta, timezone
    from handlers.survey import announceDeadlineWhenReached
    bot = MagicMock(send_message=AsyncMock())
    now = datetime.now(timezone.utc)
    first = {**META, 'deadline': (now + timedelta(seconds=30)).isoformat()}
    moved = {**META, 'deadline': (now + timedelta(days=1)).isoformat()}
    with patch('handlers.survey._TELEGRAM_CHAT_ID', '-100123'), \
         patch('handlers.survey.api_client.get_survey_meta', side_effect=[first, moved, moved]), \
         patch('handlers.common.asyncio.sleep', new_callable=AsyncMock) as mock_sleep:
        await announceDeadlineWhenReached(bot)
    assert mock_sleep.call_count == 2
    assert mock_sleep.call_args_list[1][0][0] > 3600
    bot.send_message.assert_called_once()
