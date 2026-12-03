from datetime import datetime, timezone

import pytest

from handlers.meeting_time import MSK, Parts, extract, format_meeting_time, merge, parse_announced_time, parse_meeting_time, resolve

# Wednesday, 2 Dec 2026, 12:00 MSK
NOW = datetime(2026, 12, 2, 12, 0, tzinfo=MSK)


def parsed(text):
    result = parse_meeting_time(text, NOW)
    assert result.error is None, result.error
    return result.starts_at


@pytest.mark.parametrize('text, expected', [
    ('14.12 19:00', datetime(2026, 12, 14, 19, 0)),
    ('14.12 в 19.30', datetime(2026, 12, 14, 19, 30)),
    ('19.00 15.12', datetime(2026, 12, 15, 19, 0)),
    ('12/12/2026 19:00', datetime(2026, 12, 12, 19, 0)),
    ('14 декабря в 19', datetime(2026, 12, 14, 19, 0)),
    ('5 янв. 19:00', datetime(2027, 1, 5, 19, 0)),
    ('завтра в 7 вечера', datetime(2026, 12, 3, 19, 0)),
    ('послезавтра 19ч', datetime(2026, 12, 4, 19, 0)),
    ('сегодня в 20:00', datetime(2026, 12, 2, 20, 0)),
    ('сб 18:30 мск', datetime(2026, 12, 5, 18, 30)),
    ('Ну что, собираемся в воскресенье в 19:00, читаем 1984', datetime(2026, 12, 6, 19, 0)),
    # same weekday: today if still ahead, otherwise next week
    ('в среду в 20:00', datetime(2026, 12, 2, 20, 0)),
    ('в среду в 11 утра', datetime(2026, 12, 9, 11, 0)),
    # never before noon: 1–11 without "утра" is p.m.
    ('14.12 в 8', datetime(2026, 12, 14, 20, 0)),
    ('14.12 10:00', datetime(2026, 12, 14, 22, 0)),
    ('14.12 09:30', datetime(2026, 12, 14, 21, 30)),
    ('14.12 12:00', datetime(2026, 12, 14, 12, 0)),
    ('14.12 в 11 утра', datetime(2026, 12, 14, 11, 0)),
    # words
    ('в субботу в восемь', datetime(2026, 12, 5, 20, 0)),
    ('завтра в восемь тридцать', datetime(2026, 12, 3, 20, 30)),
    ('14.12 к восьми вечера', datetime(2026, 12, 14, 20, 0)),
    ('суббота полвосьмого', datetime(2026, 12, 5, 19, 30)),
    ('в половине восьмого завтра', datetime(2026, 12, 3, 19, 30)),
    ('5 января 2028 в 8', datetime(2028, 1, 5, 20, 0)),
    # an explicit date beats a weekday
    ('в пятницу, 18 декабря, к 19.00 по Москве', datetime(2026, 12, 18, 19, 0)),
    # a past day+month without a year means next year
    ('1.12 19:00', datetime(2027, 12, 1, 19, 0)),
    # digits inside a link aren't a date or time
    ('встреча 20.12 в 19:00 https://zoom.us/j/1412190?pwd=19.30', datetime(2026, 12, 20, 19, 0)),
    ('Ё-моё, четверг, 18:00', datetime(2026, 12, 3, 18, 0)),
])
def test_parses(text, expected):
    assert parsed(text) == expected.replace(tzinfo=MSK)


@pytest.mark.parametrize('text, error', [
    ('просто текст', 'nothing'),
    ('в 19', 'no_date'),
    ('завтра', 'no_time'),
    ('14 декабря', 'no_time'),
    ('31.02 19:00', 'invalid'),
    ('сегодня в 11 утра', 'past'),
    ('02.12.2025 19:00', 'past'),
])
def test_errors(text, error):
    result = parse_meeting_time(text, NOW)
    assert result.starts_at is None
    assert result.error == error


def test_utc_now_is_converted_to_moscow():
    # 22:30 UTC on the 2nd is already the 3rd in Moscow — "завтра" is the 4th
    result = parse_meeting_time('завтра в 19:00', datetime(2026, 12, 2, 22, 30, tzinfo=timezone.utc))
    assert result.starts_at == datetime(2026, 12, 4, 19, 0, tzinfo=MSK)


def test_format():
    assert format_meeting_time(datetime(2026, 12, 6, 19, 0, tzinfo=MSK), NOW) == 'воскресенье, 6 декабря, 19:00 (мск)'
    assert format_meeting_time(datetime(2027, 1, 5, 19, 0, tzinfo=MSK), NOW) == 'вторник, 5 января 2027, 19:00 (мск)'


class TestParseAnnouncedTime:
    def test_round_trips_format(self):
        starts_at = datetime(2026, 12, 6, 19, 0, tzinfo=MSK)
        text = f'📚 Назначено заседание клуба!\n\n📖 «Х»\n🗓 {format_meeting_time(starts_at, NOW)}\n🔗 https://zoom.us/j/1'
        assert parse_announced_time(text, NOW) == starts_at

    def test_year_comes_from_send_date(self):
        # announced in December for January: the year is spelled out
        starts_at = datetime(2027, 1, 5, 19, 0, tzinfo=MSK)
        text = f'🗓 {format_meeting_time(starts_at, NOW)}'
        assert parse_announced_time(text, NOW) == starts_at
        # announced in January: no year, taken from the send date
        sent = datetime(2027, 1, 2, 10, 0, tzinfo=MSK)
        text = f'🗓 {format_meeting_time(starts_at, sent)}'
        assert '2027' not in text
        assert parse_announced_time(text, sent) == starts_at

    def test_new_time_wins_over_was_line(self):
        text = ('⚠️ Заседание перенесено!\n\n🗓 суббота, 12 декабря, 18:00 (мск)\n'
                '(было: воскресенье, 6 декабря, 19:00 (мск))')
        assert parse_announced_time(text, NOW) == datetime(2026, 12, 12, 18, 0, tzinfo=MSK)

    def test_not_an_announcement(self):
        assert parse_announced_time('Голосуем за книгу!', NOW) is None
        assert parse_announced_time(None, NOW) is None


class TestPartsAndMerge:
    def test_extract_keeps_what_it_found(self):
        parts = extract('давайте в субботу')
        assert parts.date.kind == 'weekday' and parts.time is None
        assert extract('в восемь').date is None

    def test_merge_primary_wins_fallback_fills(self):
        known = extract('суббота, 5 декабря, 19:00')
        assert resolve(merge(extract('в 20:00'), known), NOW).starts_at == datetime(2026, 12, 5, 20, 0, tzinfo=MSK)
        assert resolve(merge(extract('14.12'), known), NOW).starts_at == datetime(2026, 12, 14, 19, 0, tzinfo=MSK)
        assert resolve(merge(Parts(), known), NOW).starts_at == datetime(2026, 12, 5, 19, 0, tzinfo=MSK)

    def test_partial_result_shows_understood_parts(self):
        r = parse_meeting_time('в субботу', NOW)
        assert r.error == 'no_time' and r.day == datetime(2026, 12, 5).date() and r.time is None
        r = parse_meeting_time('31.02 19:00', NOW)
        assert r.error == 'invalid' and r.bad_date == '31.02' and r.time.hour == 19
