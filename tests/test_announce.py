from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import handlers.announce as announce
from handlers.announce import WITHDRAWN_TEXT, withdraw_recommendation, announce_book, announce_removal, book_announcement, entities_within, post_recommendation, recommendation_post, removal_notice

PAYLOAD = {
    'book_id': 412, 'title': 'Бруклин', 'author_name': 'Колм Тойбин',
    'cover_url': 'https://bookclub.example/covers/412.webp',
    'member': {'telegram_id': 165605252, 'telegram_username': 'be_narangi', 'telegram_fullname': 'Daria N'},
}


@pytest.fixture(autouse=True)
def chat(monkeypatch):
    monkeypatch.setattr(announce, '_TELEGRAM_CHAT_ID', '-100123')
    monkeypatch.setattr(announce, '_FRONTEND_URL', 'https://bookclub.example')


def make_bot(first_name='Daria', username='Be_Narangi'):
    bot = AsyncMock()
    bot.get_chat_member.return_value = MagicMock(user=MagicMock(first_name=first_name, username=username))
    bot.send_photo.return_value = MagicMock(chat_id=-100123, message_id=77)
    bot.send_message.return_value = MagicMock(chat_id=-100123, message_id=78)
    return bot


def test_text_mentions_the_member_and_escapes():
    text = book_announcement('Ди<а>', 42, 'Тот & этот', 'Автор')
    assert text.startswith('Новая книга в списке от <a href="tg://user?id=42">Ди&lt;а&gt;</a>!')
    assert 'Название: «Тот &amp; этот»' in text
    assert 'Автор: Автор' in text
    assert text.endswith('Удачи на голосовании. 😈')


def test_text_without_author_or_id():
    text = book_announcement('Mila', None, 'Рай', None)
    assert 'tg://user' not in text
    assert 'Автор' not in text


@pytest.mark.asyncio
async def test_posts_the_cover_with_caption_and_button():
    bot = make_bot()
    with patch('handlers.announce.api_client.fetch_image', AsyncMock(return_value=b'img')):
        sent = await announce_book(bot, PAYLOAD)
    assert sent == {'chat_id': -100123, 'message_id': 77}
    kwargs = bot.send_photo.call_args.kwargs
    assert kwargs['chat_id'] == '-100123' and kwargs['photo'] == b'img' and kwargs['parse_mode'] == 'HTML'
    assert kwargs['caption'].startswith('Новая книга в списке от @Be_Narangi!')
    assert kwargs['reply_markup'].inline_keyboard[0][0].url == 'https://bookclub.example/books/412'
    bot.send_message.assert_not_called()


@pytest.mark.asyncio
async def test_photo_failure_falls_back_to_text():
    bot = make_bot()
    bot.send_photo.side_effect = Exception('bad photo')
    with patch('handlers.announce.api_client.fetch_image', AsyncMock(return_value=b'img')):
        sent = await announce_book(bot, PAYLOAD)
    assert sent['message_id'] == 78
    assert 'Бруклин' in bot.send_message.call_args.kwargs['text']


@pytest.mark.asyncio
async def test_no_cover_posts_text():
    bot = make_bot()
    fetch = AsyncMock()
    with patch('handlers.announce.api_client.fetch_image', fetch):
        await announce_book(bot, {**PAYLOAD, 'cover_url': None})
    fetch.assert_not_called()
    bot.send_photo.assert_not_called()
    bot.send_message.assert_called_once()


@pytest.mark.asyncio
async def test_name_falls_back_when_telegram_wont_say():
    bot = make_bot()
    bot.get_chat_member.side_effect = Exception('not found')
    with patch('handlers.announce.api_client.fetch_image', AsyncMock(return_value=None)):
        await announce_book(bot, PAYLOAD)
    assert 'от @be_narangi!' in bot.send_message.call_args.kwargs['text']
    no_nick = {**PAYLOAD, 'member': {**PAYLOAD['member'], 'telegram_username': None}}
    with patch('handlers.announce.api_client.fetch_image', AsyncMock(return_value=None)):
        await announce_book(bot, no_nick)
    assert '>Daria N</a>' in bot.send_message.call_args.kwargs['text']


@pytest.mark.asyncio
async def test_without_a_username_the_first_name_is_linked():
    bot = make_bot(username=None)
    with patch('handlers.announce.api_client.fetch_image', AsyncMock(return_value=None)):
        await announce_book(bot, PAYLOAD)
    assert 'от <a href="tg://user?id=165605252">Daria</a>!' in bot.send_message.call_args.kwargs['text']


@pytest.mark.asyncio
async def test_without_chat_id_it_refuses(monkeypatch):
    monkeypatch.setattr(announce, '_TELEGRAM_CHAT_ID', '')
    with pytest.raises(RuntimeError):
        await announce_book(make_bot(), PAYLOAD)


def test_removal_notice_reads_without_gender():
    text = removal_notice('Daria', 42, 'Рай', 'Абдулразак Гурна')
    assert text == '<a href="tg://user?id=42">Daria</a> убирает из очереди «Рай», Абдулразак Гурна.'
    assert removal_notice('@Be_Narangi', 42, 'Рай', None) == '@Be_Narangi убирает из очереди «Рай».'
    assert removal_notice('Mila', None, 'A & B', None) == 'Mila убирает из очереди «A &amp; B».'


@pytest.mark.asyncio
async def test_removal_is_posted_as_text():
    bot = make_bot()
    sent = await announce_removal(bot, PAYLOAD)
    assert sent == {'chat_id': -100123, 'message_id': 78}
    kwargs = bot.send_message.call_args.kwargs
    assert kwargs['chat_id'] == '-100123' and kwargs['parse_mode'] == 'HTML'
    assert kwargs['text'] == '@Be_Narangi убирает из очереди «Бруклин», Колм Тойбин.'
    bot.send_photo.assert_not_called()


def test_recommendation_post_quotes_and_counts_utf16():
    html_text, start = recommendation_post('@Be_Narangi', 42, 'Смотрите «Дюну» 🎬 <3')
    assert html_text == '@Be_Narangi советует:\n<blockquote>Смотрите «Дюну» 🎬 &lt;3</blockquote>\nЗаписал в рекомендации на сайте.'
    assert start == len('@Be_Narangi советует:\n')
    _, start2 = recommendation_post('Даша 🌸', None, 'x')
    assert start2 == len('Даша ') + 2 + len(' советует:\n')  # the emoji is two UTF-16 units


def test_entities_within_keeps_the_texts_own_shifted():
    def ent(type_, offset, length):
        e = MagicMock(type=type_, offset=offset, length=length)
        e.to_dict.return_value = {'type': type_, 'offset': offset, 'length': length}
        return e
    start, length = 23, 30
    got = entities_within([ent('mention', 0, 11), ent('blockquote', 23, 30), ent('url', 30, 10), ent('bold', 50, 5)], start, length)
    assert got == [{'type': 'url', 'offset': 7, 'length': 10}]


@pytest.mark.asyncio
async def test_recommendation_is_posted_with_a_button():
    bot = make_bot()
    sent_msg = MagicMock(chat_id=-100123, message_id=90, entities=[])
    sent_msg.date.isoformat.return_value = '2026-12-08T12:00:00+00:00'
    bot.send_message.return_value = sent_msg
    sent = await post_recommendation(bot, {'text': 'Почитайте Левонтину', 'member': PAYLOAD['member']})
    assert sent == {'chat_id': -100123, 'message_id': 90, 'date': '2026-12-08T12:00:00+00:00', 'entities': []}
    kwargs = bot.send_message.call_args.kwargs
    assert kwargs['text'].startswith('@Be_Narangi советует:\n<blockquote>Почитайте Левонтину</blockquote>')
    assert kwargs['reply_markup'].inline_keyboard[0][0].url == 'https://bookclub.example/recommendations'


@pytest.mark.asyncio
async def test_withdrawal_deletes_the_post():
    bot = make_bot()
    assert await withdraw_recommendation(bot, {'chat_id': -100123, 'message_id': 90}) == {'deleted': True}
    bot.delete_message.assert_called_once_with(chat_id=-100123, message_id=90)
    bot.edit_message_text.assert_not_called()


@pytest.mark.asyncio
async def test_an_old_post_is_rewritten_instead():
    bot = make_bot()
    bot.delete_message.side_effect = Exception('message can\'t be deleted')
    assert await withdraw_recommendation(bot, {'chat_id': -100123, 'message_id': 90}) == {'deleted': False}
    bot.edit_message_text.assert_called_once_with(chat_id=-100123, message_id=90, text=WITHDRAWN_TEXT, reply_markup=None)
