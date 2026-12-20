"""POST / (the Telegram webhook) only lets through updates carrying the
secret_token given to setWebhook, in X-Telegram-Bot-Api-Secret-Token.

Nothing here reaches Telegram or the club chat: the module's Application is
swapped for a mock, and the TestClient is never entered as a context manager,
so the startup hook (initialize + deadline/meeting timers) never runs."""
import importlib
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

SECRET = 'test-webhook-secret'
UPDATE = {'update_id': 1}


@pytest.fixture
def webhook(monkeypatch):
    # Building the module's Application needs some token; a fake one is
    # never sent anywhere since that Application is replaced below.
    monkeypatch.setenv('BOT_TOKEN', '123456:TEST-TOKEN')
    index = importlib.import_module('api.index')
    tg_app = MagicMock()
    tg_app.running = True
    tg_app.process_update = AsyncMock()
    monkeypatch.setattr(index, '_tg_app', tg_app)
    monkeypatch.setattr(index, '_WEBHOOK_SECRET', SECRET)
    return TestClient(index.app), tg_app


def test_no_secret_header_is_rejected(webhook):
    client, tg_app = webhook
    response = client.post('/', json=UPDATE)
    assert response.status_code == 403
    tg_app.process_update.assert_not_awaited()


def test_wrong_secret_is_rejected(webhook):
    client, tg_app = webhook
    response = client.post('/', json=UPDATE, headers={'X-Telegram-Bot-Api-Secret-Token': 'wrong-secret'})
    assert response.status_code == 403
    tg_app.process_update.assert_not_awaited()


def test_right_secret_is_processed(webhook):
    client, tg_app = webhook
    response = client.post('/', json=UPDATE, headers={'X-Telegram-Bot-Api-Secret-Token': SECRET})
    assert response.status_code == 200
    tg_app.process_update.assert_awaited_once()
    assert tg_app.process_update.await_args.args[0].update_id == 1


def test_empty_configured_secret_rejects_everything(webhook, monkeypatch):
    # A misconfigured (empty) TELEGRAM_WEBHOOK_SECRET must not let an empty header through
    client, tg_app = webhook
    monkeypatch.setattr('api.index._WEBHOOK_SECRET', '')
    response = client.post('/', json=UPDATE, headers={'X-Telegram-Bot-Api-Secret-Token': ''})
    assert response.status_code == 403
    tg_app.process_update.assert_not_awaited()
