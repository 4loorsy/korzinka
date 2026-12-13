import json
import sqlite3
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.catalog import load_catalog
from backend.orders import OrderError, OrderService
from backend.telegram import TelegramGateway, TelegramUncertain
from test_integration import KEY, FakeTelegram, payload, setup, signed, submit


def headers(user_id=42):
    return {"X-Telegram-Init-Data": signed(user_id)}


def test_telegram_account_has_customer_role_and_persists(setup):
    app, gateway, _ = setup
    client = app.test_client()
    profile = client.get("/api/me", headers=headers()).json["account"]
    assert profile["id"] == 42
    assert profile["roles"] == ["customer"]
    gateway.couriers.add(42)
    assert client.get("/api/me", headers=headers()).json["account"]["roles"] == ["customer", "courier"]
    with app.extensions["orders"].connect() as db:
        assert db.execute("SELECT COUNT(*) FROM accounts WHERE telegram_id=42").fetchone()[0] == 1


@pytest.mark.parametrize("method,path", [
    ("get", "/api/courier/orders"), ("post", "/api/courier/orders/any/accept"),
    ("post", "/api/courier/orders/any/complete")])
def test_customer_cannot_grant_self_courier_permissions(setup, method, path):
    app, _, _ = setup
    client = app.test_client()
    assert getattr(client, method)(path, headers=headers(), json={"role": "courier", "user_id": 77}).status_code == 403
    assert getattr(client, method)(path).status_code == 401


def test_courier_workflow_private_queues_and_completion(setup):
    app, gateway, _ = setup
    gateway.couriers.update({77, 78})
    client = app.test_client()
    order_id = submit(client).json["order"]["id"]
    available = client.get("/api/courier/orders", headers=headers(77)).json["orders"]
    assert [o["id"] for o in available] == [order_id]
    assert available[0]["customer"]["name"] == "Тест (@test)"
    accepted = client.post(f"/api/courier/orders/{order_id}/accept", headers=headers(77), json={"user_id": 78})
    assert accepted.status_code == 200 and accepted.json["order"]["status"] == "accepted"
    assert client.post(f"/api/courier/orders/{order_id}/accept", headers=headers(77)).status_code == 200
    assert len(gateway.accepted) == 1
    assert client.post(f"/api/courier/orders/{order_id}/accept", headers=headers(78)).status_code == 409
    assert client.get("/api/courier/orders", headers=headers(78)).json["orders"] == []
    assert client.get("/api/courier/orders?scope=mine", headers=headers(78)).json["orders"] == []
    assert client.get("/api/courier/orders?scope=mine", headers=headers(77)).json["orders"][0]["id"] == order_id
    assert client.post(f"/api/courier/orders/{order_id}/complete", headers=headers(78)).status_code == 404
    assert client.post(f"/api/courier/orders/{order_id}/complete", headers=headers(77)).status_code == 200
    assert client.post(f"/api/courier/orders/{order_id}/complete", headers=headers(77)).status_code == 200
    assert len(gateway.completed) == 1
    history = client.get("/api/orders", headers=headers()).json["orders"][0]
    assert history["status"] == "completed" and history["completedAt"]
    assert "customer" not in history
    assert submit(client).json["order"]["id"] == order_id
    assert len(gateway.sent) == 1


def test_revoking_membership_takes_effect_on_next_request(setup):
    app, gateway, _ = setup
    gateway.couriers.add(77)
    client = app.test_client()
    order_id = submit(client).json["order"]["id"]
    assert client.get("/api/me", headers=headers(77)).json["account"]["roles"] == ["customer", "courier"]
    gateway.couriers.remove(77)
    assert client.get("/api/courier/orders", headers=headers(77)).status_code == 403
    assert client.post(f"/api/courier/orders/{order_id}/accept", headers=headers(77)).status_code == 403


def test_telegram_membership_outage_fails_closed(setup):
    app, gateway, _ = setup
    gateway.membership_failure = TelegramUncertain()
    client = app.test_client()
    profile = client.get("/api/me", headers=headers()).json["account"]
    assert profile["roles"] == ["customer"] and profile["courierAccessError"]
    assert client.get("/api/courier/orders", headers=headers()).status_code == 503
    assert client.get("/api/orders", headers=headers()).status_code == 200


def test_chat_and_mini_app_share_atomic_assignment(setup):
    app, gateway, _ = setup
    order_id = submit(app.test_client()).json["order"]["id"]
    service = app.extensions["orders"]
    def claim(user_id):
        try:
            order = service.claim(order_id, {"id": user_id, "first_name": "Курьер"}, 101 if user_id == 77 else None)
            return order["status"]
        except OrderError as exc:
            return exc.status
    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(claim, [77, 78]))
    assert sorted(result, key=str) == sorted(["accepted", 409], key=str)
    assert len(gateway.accepted) == 1


def test_previous_database_is_migrated_without_losing_orders(tmp_path):
    path = tmp_path / "orders.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("""CREATE TABLE orders (id TEXT PRIMARY KEY, user_id INTEGER NOT NULL,
          request_key TEXT NOT NULL, request_json TEXT NOT NULL, payload TEXT NOT NULL,
          status TEXT NOT NULL, message_id INTEGER, created REAL NOT NULL, courier TEXT,
          UNIQUE(user_id, request_key))""")
        old = {"id": "previous", "date": 1, "items": [], "amount": 230}
        db.execute("INSERT INTO orders VALUES (?,42,?,'{}',?,'sent',101,1,NULL)", (old["id"], KEY, json.dumps(old)))
    service = OrderService(tmp_path, load_catalog(), FakeTelegram())
    assert service.list_for(42)[0]["id"] == "previous"
    service.claim("previous", {"id": 77, "first_name": "Курьер"})
    assert service.list_for_courier(77, "mine")[0]["id"] == "previous"


@pytest.mark.parametrize("status,is_member,allowed", [
    ("member", None, True), ("administrator", None, True), ("creator", None, True),
    ("left", None, False), ("kicked", None, False), ("restricted", False, False), ("restricted", True, True)])
def test_telegram_membership_statuses(monkeypatch, status, is_member, allowed):
    gateway = TelegramGateway("fake", "-100123")
    monkeypatch.setattr(gateway, "call", lambda method, data: {"status": status, "is_member": is_member})
    assert gateway.is_courier(77) is allowed


def test_group_button_checks_membership_and_assigns_courier_account(setup, monkeypatch):
    from backend import bot_handlers
    app, gateway, settings = setup
    gateway.couriers.add(77)
    order_id = submit(app.test_client()).json["order"]["id"]
    answers = []
    class Bot:
        def callback_query_handler(self, **kwargs):
            def register(handler):
                self.handler = handler
                return handler
            return register

        def answer_callback_query(self, callback_id, text, **kwargs):
            answers.append(text)
    bot = Bot()
    monkeypatch.setattr(bot_handlers, "TelegramGateway", lambda *args: gateway)
    bot_handlers.register_mini_app_handlers(bot, settings)
    call = SimpleNamespace(id="callback", data=f"mini_accept|{order_id}",
        message=SimpleNamespace(chat=SimpleNamespace(id=-100123), message_id=101),
        from_user=SimpleNamespace(id=42, first_name="Покупатель", last_name=None, username=None))
    bot.handler(call)
    assert not gateway.accepted
    call.from_user.id = 77
    bot.handler(call)
    assert len(gateway.accepted) == 1
    assert app.extensions["orders"].list_for_courier(77, "mine")[0]["id"] == order_id
    assert answers[-1] == "Заказ принят"
