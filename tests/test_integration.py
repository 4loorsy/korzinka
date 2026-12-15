import hashlib
import hmac
import json
import time
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode

import pytest

from backend.config import Settings
from backend.telegram import TelegramRejected, TelegramUncertain
from backend.web import create_app

TOKEN = "123456789:test-only-token"
KEY = "test-order-key-0001"


def signed(user_id=42, timestamp=None, token=TOKEN):
    fields = {"auth_date": str(timestamp if timestamp is not None else int(time.time())),
              "user": json.dumps({"id": user_id, "first_name": "Тест", "username": "test"})}
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    check = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


class FakeTelegram:
    def __init__(self):
        self.sent, self.notifications, self.failure = [], [], None
        self.can_notify = True
        self.couriers = set()
        self.membership_failure = None
        self.accepted, self.completed = [], []

    def send_order(self, order, user):
        self.sent.append((order, user))
        if self.failure:
            raise self.failure
        return 101

    def notify(self, user_id, text):
        self.notifications.append((user_id, text))
        return self.can_notify

    def is_courier(self, user_id):
        if self.membership_failure:
            raise self.membership_failure
        return user_id in self.couriers

    def order_accepted(self, order, customer_id, message_id):
        self.accepted.append((order, customer_id, message_id))

    def order_completed(self, order, customer_id):
        self.completed.append((order, customer_id))


@pytest.fixture
def setup(tmp_path):
    gateway = FakeTelegram()
    settings = Settings(TOKEN, "-100123", tmp_path)
    app = create_app(settings, gateway)
    app.testing = True
    return app, gateway, settings


def payload(**changes):
    return {"items": [{"id": "milk1", "quantity": 2}], "mode": "delivery",
            "shippingId": "pickup_delivery", "address": {"city": "Москва", "street": "Тестовая, 1"}, **changes}


def submit(client, body=None, key=KEY, auth=None):
    return client.post("/api/orders", json=body or payload(), headers={
        "X-Telegram-Init-Data": auth if auth is not None else signed(), "Idempotency-Key": key})


def test_order_delivered_once_and_persisted(setup):
    app, gateway, settings = setup
    with app.test_client() as client:
        first = submit(client, payload(amount=1, price=1, user_id=999))
        assert first.status_code == 201
        order = first.json["order"]
        assert order["amount"] == 260  # 2 × 115 + 30, never trust submitted totals.
        assert order["paymentStatus"] == "unpaid"
        assert submit(client).json["order"]["id"] == order["id"]
        assert len(gateway.sent) == 1
        assert gateway.sent[0][1]["id"] == 42
        assert gateway.notifications[0][0] == 42
    restarted = create_app(settings, gateway)
    with restarted.test_client() as client:
        assert client.get("/api/orders", headers={"X-Telegram-Init-Data": signed()}).json["orders"][0]["id"] == order["id"]
        assert client.get("/api/orders", headers={"X-Telegram-Init-Data": signed(43)}).json["orders"] == []


@pytest.mark.parametrize("auth", ["", signed(token="wrong-token"), signed(timestamp=1), signed(timestamp=int(time.time()) + 500)])
def test_unauthorized_orders_are_not_sent(setup, auth):
    app, gateway, _ = setup
    assert submit(app.test_client(), auth=auth).status_code == 401
    assert not gateway.sent


@pytest.mark.parametrize("body", [payload(items=[]), payload(items=[{"id": "missing", "quantity": 1}]),
    payload(items=[{"id": "milk1", "quantity": True}]), payload(items=[{"id": "milk1", "quantity": -1}]),
    payload(items=[{"id": "milk1", "quantity": 100}]), payload(items=[{"id": "milk1", "quantity": 1}] * 2),
    payload(address={"city": " ", "street": "x"}), payload(shippingId="free_shipping"),
    payload(address={"city": "Москва", "street": "x", "postal": "abcdef"}), payload(mode="anything")])
def test_invalid_orders_are_not_sent(setup, body):
    app, gateway, _ = setup
    assert submit(app.test_client(), body).status_code == 400
    assert not gateway.sent


def test_pickup_is_saved_without_sending_to_couriers(setup):
    app, gateway, _ = setup
    gateway.couriers.add(77)
    gateway.can_notify = False
    client = app.test_client()
    pickup = payload(mode="pickup", address=None)
    response = submit(client, pickup)
    assert response.status_code == 201
    order = response.json["order"]
    assert order["amount"] == 230
    assert order["customerNotified"] is False
    assert not gateway.sent
    customer = {"X-Telegram-Init-Data": signed()}
    courier = {"X-Telegram-Init-Data": signed(77)}
    assert client.get("/api/orders", headers=customer).json["orders"][0]["id"] == order["id"]
    assert client.get("/api/courier/orders", headers=courier).json["orders"] == []
    assert client.post(f"/api/courier/orders/{order['id']}/accept", headers=courier).status_code == 404
    assert app.extensions["orders"].accept(order["id"], "Курьер", 101) is None
    assert submit(client, pickup).json["order"]["id"] == order["id"]
    assert len(gateway.notifications) == 1
    assert "самовывоз" in gateway.notifications[0][1]
    assert not gateway.sent


def test_explicit_rejection_can_retry_but_does_not_confirm(setup):
    app, gateway, _ = setup
    gateway.failure = TelegramRejected("Бот не может писать в группу")
    client = app.test_client()
    assert submit(client).status_code == 502
    gateway.failure = None
    assert submit(client).status_code == 201


def test_unknown_delivery_is_never_blindly_resent(setup):
    app, gateway, _ = setup
    gateway.failure = TelegramUncertain()
    client = app.test_client()
    assert submit(client).status_code == 409
    gateway.failure = None
    assert submit(client).status_code == 409
    assert len(gateway.sent) == 1
    service = app.extensions["orders"]
    order = service.list_for(42)[0]
    # Staff can confirm actual receipt using the original group button.
    assert service.accept(order["id"], "Курьер", 101) == 42
    assert submit(client).status_code == 201
    assert len(gateway.sent) == 1


def test_courier_accept_is_atomic_and_appears_in_mini_app(setup):
    app, _, _ = setup
    order_id = submit(app.test_client()).json["order"]["id"]
    service = app.extensions["orders"]
    assert service.accept(order_id, "Чужое сообщение", 999) is None
    with ThreadPoolExecutor(max_workers=2) as pool:
        accepted = list(pool.map(lambda courier: service.accept(order_id, courier, 101), ["Первый", "Второй"]))
    assert accepted.count(42) == 1
    assert service.list_for(42)[0]["accepted"] is True


def test_parallel_submit_and_changed_payload(setup):
    app, gateway, _ = setup
    def send(_):
        return submit(app.test_client())
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(send, range(2)))
    assert all(r.status_code in (201, 409) for r in responses)
    assert len(gateway.sent) == 1
    assert submit(app.test_client(), payload(mode="pickup")).status_code == 409


@pytest.mark.parametrize("path", ["/.env", "/bot.py", "/data/orders.sqlite3", "/backend/config.py", "/tools/export_catalog.py"])
def test_private_files_are_never_served(setup, path):
    app, _, _ = setup
    assert app.test_client().get(path).status_code == 404


def test_github_pages_cors_and_untrusted_origins(setup):
    _, gateway, settings = setup
    origin = "https://acerman-loxnezzz.github.io"
    app = create_app(replace(settings, allowed_origins=(origin,)), gateway)
    client = app.test_client()
    preflight = client.options("/api/orders", headers={"Origin": origin,
        "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "x-telegram-init-data,idempotency-key,content-type"})
    assert preflight.status_code == 204
    assert preflight.headers["Access-Control-Allow-Origin"] == origin
    assert "Idempotency-Key" in preflight.headers["Access-Control-Allow-Headers"]
    result = client.post("/api/orders", json=payload(), headers={"Origin": origin,
        "X-Telegram-Init-Data": signed(), "Idempotency-Key": KEY})
    assert result.status_code == 201
    assert result.headers["Access-Control-Allow-Origin"] == origin
    denied = client.options("/api/orders", headers={"Origin": "https://unknown.example"})
    assert denied.status_code == 403
    assert "Access-Control-Allow-Origin" not in denied.headers
    # CORS alone never grants authentication.
    assert client.get("/api/orders", headers={"Origin": origin}).status_code == 401
