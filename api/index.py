import asyncio
import hmac
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from fastapi import FastAPI, Request, Response
from telegram import Update
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters
from dotenv import load_dotenv

load_dotenv()

from handlers.common import helpCommand, hello, myid
from handlers.books import (
    addBook, removeBook, removeBookCallback, myBooks,
    addCover, pickCoverCallback, coverCallback,
    addDiscussion, pickDiscussionCallback,
    uploadCoverPhoto, cancelCoverUploadCallback,
    REMOVE, PICK_COVER, PICK_DISCUSSION, COVER_GOOGLE, COVER_LITRES, COVER_SKIP, COVER_UPLOAD_CANCEL,
)
from handlers.polls import createPoll, pollResults, secondRound
from handlers.survey import surveyStart, surveyRemind, finalizeSurvey, announceDeadlineWhenReached, remindBeforeDeadline
from handlers.welcome import welcomeNewMembers
from handlers.search import searchBooks
from handlers.recommendations import addRecommendation
from handlers.meetings import (
    scheduleMeeting, answerMeetingQuestion, confirmMeetingCallback, cancelMeetingDraftCallback,
    restoreMeetingReminder,
    MEETING_OK, MEETING_NO,
)


def _build_app() -> Application:
    # Default read/write timeouts (~5s) are too short for sending a
    # multi-photo cover media group (up to MAX_MEDIA_GROUP_SIZE images,
    # each up to a few MB) — bump them so a slow upload times out on
    # Telegram's own terms instead of ours. media_write_timeout covers
    # photo/media uploads specifically; write_timeout covers everything else.
    tg_app = (
        Application.builder()
        .token(os.getenv('BOT_TOKEN', ''))
        .read_timeout(30)
        .write_timeout(30)
        .media_write_timeout(60)
        .connect_timeout(15)
        .pool_timeout(10)
        .build()
    )
    tg_app.add_handler(CommandHandler('help', helpCommand))
    tg_app.add_handler(CommandHandler('hello', hello))
    tg_app.add_handler(CommandHandler('myid', myid))
    tg_app.add_handler(CommandHandler('add', addBook))
    tg_app.add_handler(CommandHandler('remove', removeBook))
    tg_app.add_handler(CallbackQueryHandler(removeBookCallback, pattern=f'^{REMOVE}:'))
    tg_app.add_handler(CommandHandler('discussion', addDiscussion))
    tg_app.add_handler(CallbackQueryHandler(pickDiscussionCallback, pattern=f'^{PICK_DISCUSSION}:'))
    tg_app.add_handler(CommandHandler('cover', addCover))
    tg_app.add_handler(CallbackQueryHandler(pickCoverCallback, pattern=f'^{PICK_COVER}:'))
    tg_app.add_handler(CallbackQueryHandler(cancelCoverUploadCallback, pattern=f'^{COVER_UPLOAD_CANCEL}$'))
    tg_app.add_handler(CallbackQueryHandler(coverCallback, pattern=f'^({COVER_GOOGLE}|{COVER_LITRES}|{COVER_SKIP})'))
    tg_app.add_handler(MessageHandler(filters.PHOTO & filters.REPLY, uploadCoverPhoto))
    tg_app.add_handler(CommandHandler('my_books', myBooks))
    tg_app.add_handler(CommandHandler('search', searchBooks))
    tg_app.add_handler(CommandHandler('recommend', addRecommendation))
    tg_app.add_handler(CommandHandler('meeting', scheduleMeeting))
    tg_app.add_handler(CallbackQueryHandler(confirmMeetingCallback, pattern=f'^{MEETING_OK}:'))
    tg_app.add_handler(CallbackQueryHandler(cancelMeetingDraftCallback, pattern=f'^{MEETING_NO}$'))
    # Text replies — the handler itself ignores anything that isn't a reply to its /meeting question
    tg_app.add_handler(MessageHandler(filters.TEXT & filters.REPLY & ~filters.COMMAND, answerMeetingQuestion))
    tg_app.add_handler(CommandHandler('create_poll', createPoll))
    tg_app.add_handler(CommandHandler('results', pollResults))
    tg_app.add_handler(CommandHandler('second_round', secondRound))
    tg_app.add_handler(CommandHandler('survey_start', surveyStart))
    tg_app.add_handler(CommandHandler('survey_remind', surveyRemind))
    tg_app.add_handler(CommandHandler('finalize', finalizeSurvey))
    tg_app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, welcomeNewMembers))
    return tg_app

_tg_app = _build_app()

app = FastAPI()

# asyncio keeps only weak references to tasks — hold the startup background
# tasks here so they can't be garbage-collected mid-sleep.
_background_tasks: set[asyncio.Task] = set()


@app.on_event('startup')
async def _on_startup():
    # Needed here (not just lazily on first webhook call below) so the
    # deadline-watch task below can send a message through _tg_app.bot even
    # if no Telegram update arrives before the survey's deadline.
    await _tg_app.initialize()
    for coro in (announceDeadlineWhenReached(_tg_app.bot), remindBeforeDeadline(_tg_app.bot), restoreMeetingReminder(_tg_app.bot)):
        task = asyncio.create_task(coro)
        _background_tasks.add(task)
        task.add_done_callback(_background_tasks.discard)


# Telegram echoes the secret_token given to setWebhook in this header on every
# update — without the check anyone who knows the URL could post forged updates
# (e.g. a command "from" an admin). Empty secret = reject everything (compose
# requires TELEGRAM_WEBHOOK_SECRET, so that only happens on a misconfig).
_WEBHOOK_SECRET = os.getenv('TELEGRAM_WEBHOOK_SECRET', '')


def _is_from_telegram(request: Request) -> bool:
    received = request.headers.get('X-Telegram-Bot-Api-Secret-Token', '')
    return bool(_WEBHOOK_SECRET) and hmac.compare_digest(received, _WEBHOOK_SECRET)


@app.post('/')
async def webhook(request: Request) -> Response:
    if not _is_from_telegram(request):
        return Response(status_code=403)
    if not _tg_app.running:
        await _tg_app.initialize()
    data = await request.json()
    update = Update.de_json(data, _tg_app.bot)
    await _tg_app.process_update(update)
    return Response(status_code=200)
