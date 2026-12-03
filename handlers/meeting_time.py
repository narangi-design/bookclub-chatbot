"""Pure helpers for /meeting: pull a meeting date and time out of free
Russian text ("собираемся в воскресенье в 19:00", "14.12 в 19.30", "завтра в
восемь вечера") and format them back. All times are Moscow time — the club's
timezone; "мск"/"по Москве" in the text is simply ignored.

Date and time are extracted separately (`extract` → `Parts`) so the bot can
assemble them across messages: whatever one message is missing, a reply can
fill in (`merge`), and `resolve` turns the result into a datetime or says
what's wrong.

Deliberately a small hand-rolled parser rather than a library: the input is
usually a chat message with other numbers in it (book years, page counts),
and a predictable "first date-like + first time-like token" rule is easier to
reason about. Misparses are harmless anyway — the bot always asks to confirm.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

MSK = ZoneInfo('Europe/Moscow')

_MONTHS_GEN = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля',
               'августа', 'сентября', 'октября', 'ноября', 'декабря']
_WEEKDAYS = ['понедельник', 'вторник', 'среда', 'четверг', 'пятница', 'суббота', 'воскресенье']

# First three letters → month; 'май' covers both "май" and "мая".
_MONTH_PREFIXES = {'янв': 1, 'фев': 2, 'мар': 3, 'апр': 4, 'мая': 5, 'май': 5, 'июн': 6,
                   'июл': 7, 'авг': 8, 'сен': 9, 'окт': 10, 'ноя': 11, 'дек': 12}
_MONTH_WORDS = (r'(?:январ[яь]|феврал[яь]|марта?|апрел[яь]|ма[яй]|июн[яь]|июл[яь]|августа?|'
                r'сентябр[яь]|октябр[яь]|ноябр[яь]|декабр[яь]|'
                r'янв|фев|апр|авг|сент?|окт|нояб?|дек)\.?(?!\w)')

_WEEKDAY_PATTERNS = [
    r'понедельник\w*|пн',
    r'вторник\w*|вт',
    r'сред[ауы]|ср',
    r'четверг\w*|чт',
    r'пятниц[ауы]|пт',
    r'суббот[ауы]|сб',
    r'воскресень[ея]|вс',
]

# "в восемь", "к восьми"
_HOUR_WORDS = {
    'один': 1, 'одного': 1, 'два': 2, 'двух': 2, 'три': 3, 'трех': 3, 'четыре': 4, 'четырех': 4,
    'пять': 5, 'пяти': 5, 'шесть': 6, 'шести': 6, 'семь': 7, 'семи': 7, 'восемь': 8, 'восьми': 8,
    'девять': 9, 'девяти': 9, 'десять': 10, 'десяти': 10, 'одиннадцать': 11, 'одиннадцати': 11,
    'двенадцать': 12, 'двенадцати': 12,
}
# "полвосьмого", "в половине восьмого" = 7:30
_HALF_WORDS = {
    'первого': 1, 'второго': 2, 'третьего': 3, 'четвертого': 4, 'пятого': 5, 'шестого': 6,
    'седьмого': 7, 'восьмого': 8, 'девятого': 9, 'десятого': 10, 'одиннадцатого': 11, 'двенадцатого': 12,
}
_MINUTE_WORDS = {'пятнадцать': 15, 'тридцать': 30, 'сорок пять': 45}

# The club never meets before noon: without "утра", 1–11 o'clock means
# p.m. ("в 8", "10:00" → 20:00, 22:00). The confirmation step shows the result.
_PM_BY_DEFAULT = range(1, 12)


def _alt(words) -> str:
    return '|'.join(sorted(map(re.escape, words), key=len, reverse=True))


_HOUR = r'(?P<h>[01]?\d|2[0-3])'
_MIN = r'(?P<m>[0-5]\d)'
_DAYPART = r'(?:\s*(?P<dp>утра|дня|вечера|ночи))?'

# (pattern, kind) — kind tells _time_from_match how to read the groups
_TIME_PATTERNS = [
    # 19:00
    (re.compile(rf'(?<![\d.:]){_HOUR}:{_MIN}(?!\d){_DAYPART}'), 'digits'),
    # в 19 / к 19.30 / в 7 вечера — but not "в 14 декабря"
    (re.compile(rf'(?<!\w)[вк]\s*{_HOUR}(?:[.:]{_MIN})?(?![\d.:])(?!\s*{_MONTH_WORDS}){_DAYPART}'), 'digits'),
    # 19.00 — skipped when it's a valid dd.mm (that's a date)
    (re.compile(rf'(?<![\d.]){_HOUR}\.{_MIN}(?![\d.]){_DAYPART}'), 'dotted'),
    # 19ч / 19 часов
    (re.compile(rf'(?<![\d.]){_HOUR}\s*(?:ч(?!\w)|час){_DAYPART}'), 'digits'),
    # в восемь / в восемь тридцать / к восьми вечера
    (re.compile(rf'(?<!\w)[вк]\s+(?P<hw>{_alt(_HOUR_WORDS)})(?:\s+(?P<mw>{_alt(_MINUTE_WORDS)}))?(?!\w){_DAYPART}'),
     'words'),
    # полвосьмого / в половине восьмого
    (re.compile(rf'(?<!\w)(?:[вк]\s+)?(?:пол\s*|половин[еуы]\s+)(?P<half>{_alt(_HALF_WORDS)})(?!\w){_DAYPART}'),
     'half'),
]

_DMY_RE = re.compile(r'(?<![\d.:/])(\d{1,2})[./](\d{1,2})(?:[./](\d{4}|\d{2}))?(?![\d:])')
_DAY_MONTH_RE = re.compile(rf'(?<!\d)(\d{{1,2}})\s*({_MONTH_WORDS})(?:\s*(\d{{4}})(?!\d))?')
_RELATIVE_RE = re.compile(r'(?<!\w)(сегодня|послезавтра|завтра)(?!\w)')
_WEEKDAY_RE = re.compile(r'(?<!\w)(' + '|'.join(f'(?:{p})' for p in _WEEKDAY_PATTERNS) + r')(?!\w)')
_URL_RE = re.compile(r'https?://\S+')


@dataclass(frozen=True)
class DateSpec:
    """A date as written, not yet resolved against "now":
    kind 'dm' → value (day, month, year|None); 'offset' → days from today;
    'weekday' → 0..6. raw = the matched text, for error messages."""
    kind: str
    value: object
    raw: str


@dataclass(frozen=True)
class Parts:
    date: DateSpec | None = None
    time: time | None = None


@dataclass
class ParseResult:
    starts_at: datetime | None = None
    # 'nothing' | 'no_date' | 'no_time' | 'past' | 'invalid' when starts_at is None
    error: str | None = None
    # What was understood, for showing back — set whenever resolvable
    day: date | None = None
    time: time | None = None
    bad_date: str | None = None  # raw text of an impossible date (31.02)


def _is_valid_day_month(day: int, month: int) -> bool:
    return 1 <= month <= 12 and 1 <= day <= 31


def _time_from_match(m: re.Match, kind: str) -> time | None:
    if kind == 'words':
        hour = _HOUR_WORDS[m['hw']]
        minute = _MINUTE_WORDS[m['mw']] if m['mw'] else 0
    elif kind == 'half':
        hour = _HALF_WORDS[m['half']] - 1 or 12  # полпервого = 12:30
        minute = 30
    else:
        hour = int(m['h'])
        minute = int(m['m']) if 'm' in m.re.groupindex and m['m'] else 0
        # bare "14.12" is a date, not 14:12
        if kind == 'dotted' and _is_valid_day_month(hour, minute):
            return None

    daypart = m['dp']
    if daypart in ('дня', 'вечера') and hour < 12:
        hour += 12
    elif daypart == 'ночи' and hour == 12:
        hour = 0
    elif daypart is None and hour in _PM_BY_DEFAULT:
        hour += 12
    return time(hour, minute)


def _find_time(text: str) -> tuple[time, tuple[int, int]] | None:
    """Earliest time-like token, with its span."""
    best = None
    for pattern, kind in _TIME_PATTERNS:
        for m in pattern.finditer(text):
            found = _time_from_match(m, kind)
            if found is None:
                continue
            if best is None or m.start() < best[1][0]:
                best = (found, m.span())
            break  # first usable match of this pattern is its earliest
    return best


def _find_date(text: str) -> DateSpec | None:
    """The most specific date-like token: an explicit day+month beats
    сегодня/завтра, which beats a weekday ("в пятницу, 18 декабря" → the 18th)."""
    candidates = []  # (priority, position, spec)

    for m in _DMY_RE.finditer(text):
        day, month = int(m.group(1)), int(m.group(2))
        if not 1 <= month <= 12:
            continue
        year = int(m.group(3)) if m.group(3) else None
        candidates.append((0, m.start(), DateSpec('dm', (day, month, year), m.group(0))))
        break
    m = _DAY_MONTH_RE.search(text)
    if m:
        year = int(m.group(3)) if m.group(3) else None
        month = _MONTH_PREFIXES[m.group(2)[:3]]
        candidates.append((0, m.start(), DateSpec('dm', (int(m.group(1)), month, year), m.group(0).strip())))
    m = _RELATIVE_RE.search(text)
    if m:
        offset = {'сегодня': 0, 'завтра': 1, 'послезавтра': 2}[m.group(1)]
        candidates.append((1, m.start(), DateSpec('offset', offset, m.group(1))))
    m = _WEEKDAY_RE.search(text)
    if m:
        word = m.group(1)
        weekday = next(i for i, p in enumerate(_WEEKDAY_PATTERNS) if re.fullmatch(p, word))
        candidates.append((2, m.start(), DateSpec('weekday', weekday, word)))

    if not candidates:
        return None
    return min(candidates, key=lambda c: (c[0], c[1]))[2]


def extract(text: str) -> Parts:
    """Date and time found in free text, each possibly missing."""
    text = _URL_RE.sub(' ', (text or '').lower().replace('ё', 'е'))
    found_time = _find_time(text)
    if found_time:
        start, end = found_time[1]
        text = text[:start] + ' ' * (end - start) + text[end:]
    return Parts(date=_find_date(text), time=found_time[0] if found_time else None)


def merge(primary: Parts, fallback: Parts) -> Parts:
    """primary's parts win; fallback fills the gaps."""
    return Parts(date=primary.date or fallback.date, time=primary.time or fallback.time)


def _resolve_day(spec: DateSpec, at: time | None, now_msk: datetime) -> date:
    """Raises ValueError for impossible dates."""
    today = now_msk.date()
    if spec.kind == 'offset':
        return today + timedelta(days=spec.value)
    if spec.kind == 'weekday':
        day = today + timedelta(days=(spec.value - today.weekday()) % 7)
        # Same weekday as today: today if the time is still ahead, else next week
        if at is not None and datetime.combine(day, at, MSK) <= now_msk:
            day += timedelta(days=7)
        return day
    d, mth, year = spec.value
    if year is None:
        day = date(today.year, mth, d)
        return day if day >= today else date(today.year + 1, mth, d)
    return date(year + 2000 if year < 100 else year, mth, d)


def resolve(parts: Parts, now: datetime) -> ParseResult:
    """Turn parts into a future Moscow datetime, or say what's missing/wrong
    (keeping whatever was understood). `now` must be tz-aware."""
    now_msk = now.astimezone(MSK)
    result = ParseResult(time=parts.time)
    if parts.date is not None:
        try:
            result.day = _resolve_day(parts.date, parts.time, now_msk)
        except ValueError:
            result.bad_date = parts.date.raw
            result.error = 'invalid'
            return result

    if result.day is None and parts.time is None:
        result.error = 'nothing'
    elif result.day is None:
        result.error = 'no_date'
    elif parts.time is None:
        result.error = 'no_time'
    else:
        starts_at = datetime.combine(result.day, parts.time, MSK)
        if starts_at <= now_msk:
            result.error = 'past'
        else:
            result.starts_at = starts_at
    return result


def parse_meeting_time(text: str, now: datetime) -> ParseResult:
    return resolve(extract(text), now)


def format_day(day: date, now: datetime | None = None) -> str:
    """'воскресенье, 14 декабря' — with the year when it isn't the current one."""
    now_year = (now or datetime.now(MSK)).astimezone(MSK).year
    year = f' {day.year}' if day.year != now_year else ''
    return f'{_WEEKDAYS[day.weekday()]}, {day.day} {_MONTHS_GEN[day.month - 1]}{year}'


def format_meeting_time(dt: datetime, now: datetime | None = None) -> str:
    """'воскресенье, 14 декабря, 19:00 (мск)'"""
    dt = dt.astimezone(MSK)
    return f'{format_day(dt.date(), now)}, {dt:%H:%M} (мск)'


_ANNOUNCED_RE = re.compile(r'^🗓 \w+, (\d{1,2}) (\w+)(?: (\d{4}))?, (\d{2}):(\d{2}) \(мск\)', re.MULTILINE)


def parse_announced_time(text: str, sent_at: datetime) -> datetime | None:
    """Read back the time from the bot's own announcement — the exact
    `🗓 <format_meeting_time>` line, with the year (when omitted) taken from
    when the announcement was sent, since that's what format_meeting_time
    compared against. The first 🗓 line wins (a "было: …" line has none)."""
    m = _ANNOUNCED_RE.search(text or '')
    if not m or m.group(2) not in _MONTHS_GEN:
        return None
    year = int(m.group(3)) if m.group(3) else sent_at.astimezone(MSK).year
    try:
        return datetime(year, _MONTHS_GEN.index(m.group(2)) + 1, int(m.group(1)),
                        int(m.group(4)), int(m.group(5)), tzinfo=MSK)
    except ValueError:
        return None
