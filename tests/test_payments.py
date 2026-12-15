from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from backend.bot_handlers import register_payment_handlers
from backend.orders import OrderError
from backend.payments import MiniPayments, PREFIX
from backend.telegram import TelegramRejected
from backend.web import create_app
from test_integration import payload, setup, signed
from test_integration import submit as submit_order


def submit(client, body=None):
    return submit_order(client, dict(body or payload(), paymentFlow="telegram"))


@pytest.fixture
def checkout(setup):
    _, gateway, settings = setup
    gateway.call = Mock(return_value="https://t.me/$test-invoice")
    settings = replace(settings, provider_token="123456:TEST:fixture")
    app = create_app(settings, gateway)
    service = app.extensions["orders"]
    return app.test_client(), gateway, MiniPayments(service, settings.provider_token)


def telegram_events(order_id, amount=26000):
    invoice = PREFIX + order_id
    query = SimpleNamespace(
        id="query-1", invoice_payload=invoice, from_user=SimpleNamespace(id=42),
        currency="RUB", total_amount=amount,
    )
    payment = SimpleNamespace(invoice_payload=invoice, currency="RUB", total_amount=amount,
                              telegram_payment_charge_id="charge-1")
    return query, payment


def test_invoice_uses_server_total_and_does_not_dispatch_before_payment(checkout):
    client, gateway, payments = checkout
    assert submit_order(client).status_code == 409
    result = submit(client, payload(amount=1))
    order_id = result.json["order"]["id"]
    assert result.json["invoiceUrl"] == "https://t.me/$test-invoice"
    invoice = gateway.call.call_args.args[1]
    assert invoice["prices"] == [{"label": "Товары", "amount": 23000}, {"label": "Доставка", "amount": 3000}]
    assert invoice["payload"] == PREFIX + order_id
    assert "provider_token" not in result.json
    assert not gateway.sent
    assert payments.orders.list_for_courier(77, "available") == []
    assert client.get(f"/api/orders/{order_id}", headers={"X-Telegram-Init-Data": signed(43)}).status_code == 404

    query, payment = telegram_events(order_id)
    payments.authorize(query)
    assert not gateway.sent
    assert submit(client).json["order"]["paymentPending"] is True
    assert gateway.call.call_count == 1
    payments.confirm(42, payment)
    payments.confirm(42, payment)
    assert len(gateway.sent) == 1
    assert gateway.sent[0][0]["paymentStatus"] == "test_paid"
    assert len(gateway.notifications) == 1
    assert submit(client).json["order"]["paymentStatus"] == "test_paid"
    assert gateway.call.call_count == 1


def test_payment_rejects_wrong_payer_amount_currency_and_duplicate_authorization(checkout):
    client, gateway, payments = checkout
    query, payment = telegram_events(submit(client).json["order"]["id"])
    query.from_user.id = 43
    with pytest.raises(OrderError):
        payments.authorize(query)
    query.from_user.id = 42
    query.total_amount = 1
    with pytest.raises(OrderError):
        payments.authorize(query)
    query.total_amount = 26000
    query.currency = "USD"
    with pytest.raises(OrderError):
        payments.authorize(query)
    query.currency = "RUB"
    payments.authorize(query)
    query.id = "query-2"
    with pytest.raises(OrderError):
        payments.authorize(query)
    with pytest.raises(OrderError):
        payments.confirm(43, payment)
    assert not gateway.sent


def test_paid_pickup_stays_out_of_courier_chat(checkout):
    client, gateway, payments = checkout
    result = submit(client, payload(mode="pickup"))
    query, payment = telegram_events(result.json["order"]["id"], 23000)
    payments.authorize(query)
    order = payments.confirm(42, payment)
    assert order["paymentStatus"] == "test_paid"
    assert order["status"] == "sent"
    assert not gateway.sent
    assert payments.orders.list_for_courier(77, "available") == []


def test_dispatch_failure_preserves_paid_order_and_does_not_reopen_invoice(checkout):
    client, gateway, payments = checkout
    query, payment = telegram_events(submit(client).json["order"]["id"])
    payments.authorize(query)
    gateway.failure = TelegramRejected("Отправка отклонена")
    with pytest.raises(OrderError):
        payments.confirm(42, payment)
    retry = submit(client).json
    assert retry["order"]["paymentStatus"] == "test_paid"
    assert retry["order"]["status"] == "dispatch_failed"
    assert "invoiceUrl" not in retry
    assert gateway.call.call_count == 1


def test_payment_updates_route_through_telegram_handlers(checkout):
    client, gateway, payments = checkout
    query, payment = telegram_events(submit(client).json["order"]["id"])
    bot = Mock()
    bot.pre_checkout_query_handler.return_value = lambda handler: setattr(bot, "authorize", handler)
    bot.message_handler.return_value = lambda handler: setattr(bot, "confirm", handler)
    register_payment_handlers(bot, payments)
    assert bot.pre_checkout_query_handler.call_args.kwargs["func"](query)
    bot.authorize(query)
    bot.answer_pre_checkout_query.assert_called_once_with(query.id, ok=True)
    message = SimpleNamespace(from_user=query.from_user, successful_payment=payment)
    assert bot.message_handler.call_args.kwargs["func"](message)
    bot.confirm(message)
    assert len(gateway.sent) == 1
