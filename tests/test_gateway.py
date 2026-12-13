"""Exercise the actual HTTP adapter, including ambiguous Telegram responses."""
from unittest.mock import Mock

import pytest
import requests

from backend.catalog import build_order, load_catalog
from backend.telegram import TelegramGateway, TelegramRejected, TelegramUncertain
from test_integration import payload, setup, signed, submit


def gateway_with(monkeypatch, body):
    post = Mock(return_value=Mock(json=Mock(return_value=body)))
    monkeypatch.setattr("backend.telegram.requests.post", post)
    return TelegramGateway("dummy-secret-token", "-100123"), post


@pytest.mark.parametrize("body", [None, [], {}, {"ok": True}, {"ok": "yes", "result": {}}, {"ok": 0}])
def test_invalid_envelope_is_uncertain(monkeypatch, body):
    gateway, _ = gateway_with(monkeypatch, body)
    with pytest.raises(TelegramUncertain):
        gateway.call("sendMessage", {})


def test_explicit_rejection_and_network_failure(monkeypatch):
    gateway, post = gateway_with(monkeypatch, {"ok": False, "description": "secret"})
    with pytest.raises(TelegramRejected):
        gateway.call("sendMessage", {})
    post.side_effect = requests.Timeout("https://api.telegram.org/botdummy-secret-token/sendMessage")
    with pytest.raises(TelegramUncertain) as error:
        gateway.call("sendMessage", {})
    assert "dummy-secret-token" not in str(error.value)
    assert gateway.notify(42, "test") is False


@pytest.mark.parametrize("result", [{}, None, [], {"message_id": True}, {"message_id": "123"}, {"message_id": 0}])
def test_malformed_message_confirmation_is_uncertain(monkeypatch, result):
    gateway, _ = gateway_with(monkeypatch, {"ok": True, "result": result})
    order = build_order(payload(), load_catalog()) | {"id": "test-order"}
    with pytest.raises(TelegramUncertain):
        gateway.send_order(order, {"id": 42, "first_name": "Test"})


@pytest.mark.parametrize("result", [None, [], {}, {"status": "unexpected"}])
def test_malformed_membership_is_uncertain(monkeypatch, result):
    gateway, _ = gateway_with(monkeypatch, {"ok": True, "result": result})
    with pytest.raises(TelegramUncertain):
        gateway.is_courier(77)


def test_actual_adapter_keeps_uncertain_order_from_resending(setup, monkeypatch):
    app, _, settings = setup
    gateway, post = gateway_with(monkeypatch, {"ok": True, "result": {}})
    app.extensions["orders"].gateway = gateway
    # The service uses its adapter attribute below; this also checks wiring.
    service = app.extensions["orders"]
    assert service.gateway is gateway
    client = app.test_client()
    assert submit(client).status_code == 409
    assert submit(client).status_code == 409
    assert post.call_count == 1


def test_blank_duplicate_auth_fields_are_rejected(setup):
    app, gateway, _ = setup
    response = submit(app.test_client(), auth=signed() + "&user=")
    assert response.status_code == 401
    assert not gateway.sent


def test_valid_confirmation_and_plain_text_formatting(monkeypatch):
    gateway, post = gateway_with(monkeypatch, {"ok": True, "result": {"message_id": 123}})
    order = build_order(payload(), load_catalog()) | {"id": "test-order"}
    assert gateway.send_order(order, {"id": 42, "first_name": "<b>Test</b>"}) == 123
    sent = post.call_args.kwargs["json"]
    assert "parse_mode" not in sent
    assert "260 ₽" in sent["text"] and "не оплачен" in sent["text"]
    assert sent["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "mini_accept|test-order"


def test_oversize_message_is_rejected_before_network(monkeypatch):
    gateway, post = gateway_with(monkeypatch, {"ok": True, "result": {"message_id": 123}})
    order = build_order(payload(), load_catalog()) | {"id": "test-order"}
    order["items"][0]["name"] = "😀" * 2200
    with pytest.raises(TelegramRejected):
        gateway.send_order(order, {"id": 42})
    post.assert_not_called()
