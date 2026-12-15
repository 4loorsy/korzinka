from unittest.mock import Mock

import pytest

from backend.telegram import TelegramRejected, TelegramUncertain
from test_integration import setup, signed


@pytest.fixture
def reviews_client(setup):
    app, gateway, _ = setup
    gateway.call = Mock(return_value={"message_id": 321})
    return app.test_client(), gateway.call


def headers(user_id=42):
    return {"X-Telegram-Init-Data": signed(user_id)}


def test_publishes_to_channel_once_and_returns_review_in_profile(reviews_client):
    client, telegram = reviews_client
    data = {"rating": 4, "text": " Всё хорошо! <3 ", "chat_id": "untrusted"}
    first = client.post("/api/reviews", json=data, headers=headers())
    assert first.status_code == 200
    review = {"rating": 4, "text": "Всё хорошо! <3", "status": "published"}
    assert first.json["review"] == review
    assert client.post("/api/reviews", json=data, headers=headers()).json["review"] == review
    assert client.get("/api/me", headers=headers()).json["account"]["review"] == review
    assert client.get("/api/me", headers=headers(43)).json["account"]["review"] is None
    telegram.assert_called_once_with("sendMessage", {
        "chat_id": "@korzinkabotreviews",
        "text": "Отзыв о Корзинке\n\n⭐⭐⭐⭐ 4/5\n\nВсё хорошо! <3",
        "link_preview_options": {"is_disabled": True},
    })


@pytest.mark.parametrize("data", [
    {"rating": True, "text": "Отзыв"}, {"rating": 6, "text": "Отзыв"},
    {"rating": 5, "text": " "}, {"rating": 5, "text": "а" * 1001},
])
def test_invalid_reviews_never_reach_telegram(reviews_client, data):
    client, telegram = reviews_client
    assert client.post("/api/reviews", json=data).status_code == 401
    assert client.post("/api/reviews", headers=headers(), json=data).status_code == 400
    telegram.assert_not_called()


@pytest.mark.parametrize("outcome", [TelegramUncertain(), {}])
def test_unconfirmed_review_is_not_resent(reviews_client, outcome):
    client, telegram = reviews_client
    if isinstance(outcome, Exception):
        telegram.side_effect = outcome
    else:
        telegram.return_value = outcome
    data = {"rating": 3, "text": "Мой отзыв"}
    for _ in range(2):
        assert client.post("/api/reviews", headers=headers(), json=data).status_code == 409
    assert client.get("/api/me", headers=headers()).json["account"]["review"]["status"] == "sending"
    telegram.assert_called_once()


def test_explicit_rejection_allows_retry(reviews_client):
    client, telegram = reviews_client
    telegram.side_effect = [TelegramRejected(), {"message_id": 321}]
    data = {"rating": 3, "text": "Мой отзыв"}
    assert client.post("/api/reviews", headers=headers(), json=data).status_code == 502
    assert client.post("/api/reviews", headers=headers(), json=data).status_code == 200
