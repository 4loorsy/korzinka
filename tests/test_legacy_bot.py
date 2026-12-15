"""Legacy chat purchases run offline; Telegram and payment calls are mocked."""
import importlib.util
import json
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
from openpyxl import load_workbook

from backend.config import ROOT, Settings
from test_integration import TOKEN


@pytest.fixture
def legacy(tmp_path, monkeypatch):
    settings = Settings(TOKEN, "-100123", tmp_path, provider_token="test-provider")
    monkeypatch.setattr(Settings, "from_env", classmethod(lambda cls: settings))
    spec = importlib.util.spec_from_file_location("legacy_bot_test", ROOT / "bot.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.bot = Mock()
    module.initialize_excel_file()
    return module


def message():
    return NS(chat=NS(id=42), from_user=NS(id=42, first_name="Тест", last_name=None, username="test"))


@pytest.mark.parametrize("delivery", [True, False])
def test_legacy_cart_invoice_totals_payload_and_payment(legacy, delivery):
    bot = legacy
    msg = message()
    product = {"label": "Очень длинное название молока " * 8,
               "prices": [NS(amount=11500)], "photo_url": "https://example.com/image.jpg"}
    bot.add_item_to_cart(msg, product, delivery)
    bot.add_item_to_cart(msg, product, delivery)
    assert bot.format_cart_summary(42)[1] == 230
    bot.send_cart_invoice(msg, delivery)
    args, kwargs = bot.bot.send_invoice.call_args
    assert args[0] == 42 and args[4:6] == ("test-provider", "RUB")
    assert sum(price.amount for price in args[6]) == 23000
    assert len(args[3].encode("utf-8")) <= 128
    assert kwargs["is_flexible"] is delivery
    shipping_id = "pickup_delivery" if delivery else None
    if delivery:
        bot.shipping(NS(id="shipping-id", from_user=msg.from_user,
            shipping_address=NS(country_code="RU", post_code="190000", city="Москва", state="", street_line1="Тестовая 1")))
        bot.bot.answer_shipping_query.assert_called_once()
    msg.successful_payment = NS(total_amount=26000 if delivery else 23000, currency="RUB",
        invoice_payload=args[3], shipping_option_id=shipping_id)
    bot.bot.send_message.reset_mock()
    bot.successful_payment(msg)
    assert bot.user_carts[42] == []
    assert 42 not in bot.pending_orders
    rows = list(load_workbook(bot.excel_file).active.values)
    assert len(rows) == 2
    assert rows[1][2] == product["label"] + " (2 шт.)"
    assert rows[1][3] == (260 if delivery else 230)
    assert rows[1][4] == ("Обычная доставка" if delivery else "Самовывоз")
    if delivery:
        assert bot.bot.send_message.call_args.args[0] == "-100123"
        assert "Тестовая 1" in rows[1][5]
    else:
        bot.bot.send_message.assert_not_called()


def test_empty_cart_never_sends_invoice(legacy):
    legacy.send_cart_invoice(message())
    legacy.bot.send_invoice.assert_not_called()


def test_review_history_is_persistent_and_separate(legacy):
    assert not legacy.has_user_reviewed(42)
    legacy.mark_user_as_reviewed(42)
    assert legacy.has_user_reviewed(42)
    assert not legacy.has_user_reviewed(43)


def test_shop_launch_uses_inline_button_with_authentication(legacy, monkeypatch):
    from dataclasses import replace

    shop_url = "https://example.com/mini-app/"
    monkeypatch.setattr(legacy, "settings", replace(legacy.settings, mini_app_url=shop_url))
    msg = message()
    msg.chat.type = "private"
    legacy.start(msg)
    keyboard = json.loads(legacy.bot.send_message.call_args.kwargs["reply_markup"].to_json())["keyboard"]
    assert keyboard[0] == [{"text": "Открыть магазин"}]
    msg.text = "Открыть магазин"
    legacy.command_pay(msg)
    inline = json.loads(legacy.bot.send_message.call_args.kwargs["reply_markup"].to_json())["inline_keyboard"]
    assert inline[0][0]["web_app"]["url"] == shop_url
