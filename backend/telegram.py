import requests


class TelegramRejected(Exception):
    """Telegram explicitly rejected the request; safe to retry."""


class TelegramUncertain(Exception):
    """Delivery is unknown; never blindly repeat a sendMessage."""


class TelegramGateway:
    def __init__(self, token, chat_id):
        self._base = f"https://api.telegram.org/bot{token}/"
        self.chat_id = chat_id

    def call(self, method, data):
        try:
            response = requests.post(self._base + method, json=data, timeout=(5, 15))
            body = response.json()
        except (requests.RequestException, ValueError):
            # Do not expose exceptions containing the token-bearing request URL.
            raise TelegramUncertain("Нет подтверждения от Telegram.") from None
        if not isinstance(body, dict) or type(body.get("ok")) is not bool:
            raise TelegramUncertain("Некорректный ответ Telegram.")
        if not body["ok"]:
            raise TelegramRejected("Telegram отклонил отправку. Проверьте права бота в группе.")
        if "result" not in body:
            raise TelegramUncertain("Нет результата от Telegram.")
        return body["result"]

    def send_order(self, order, user):
        name = " ".join(str(user.get(k, ""))[:64] for k in ("first_name", "last_name")).strip()
        username = f"@{user['username']}" if user.get("username") else "без username"
        lines = [f"Новый заказ № {order['id']} из мини-апки",
                 f"Покупатель: {name} ({username}), ID {user['id']}", "", "Товары:"]
        lines += [f"{n}. {p['name']} — {p['quantity']} × {p['price']} ₽ = {p['quantity'] * p['price']} ₽"
                  for n, p in enumerate(order["items"], 1)]
        payment = "тестовая оплата подтверждена" if order.get("paymentStatus") == "test_paid" else "не оплачен"
        lines += ["", f"Товары: {order['subtotal']} ₽", f"Доставка: {order['shipping']} ₽",
                  f"Итого: {order['amount']} ₽", f"Оплата: {payment}",
                  f"Получение: {order['fulfillment']}", f"Адрес: {order['address'] or 'Самовывоз'}"]
        text = "\n".join(lines)
        if len(text.encode("utf-16-le")) // 2 > 4096:
            raise TelegramRejected("Заказ слишком длинный. Разделите его на два заказа.")
        message = self.call("sendMessage", {"chat_id": self.chat_id, "text": text,
                         "reply_markup": {"inline_keyboard": [[{"text": "Принять заказ",
                         "callback_data": f"mini_accept|{order['id']}"}]]}})
        if not isinstance(message, dict) or type(message.get("message_id")) is not int or message["message_id"] <= 0:
            raise TelegramUncertain("Нет подтверждения отправки от Telegram.")
        return message["message_id"]

    def notify(self, user_id, text):
        try:
            self.call("sendMessage", {"chat_id": user_id, "text": text})
            return True
        except (TelegramRejected, TelegramUncertain):
            return False

    def is_courier(self, user_id):
        try:
            member = self.call("getChatMember", {"chat_id": self.chat_id, "user_id": user_id})
        except TelegramRejected:
            return False
        if not isinstance(member, dict) or member.get("status") not in (
                "creator", "administrator", "member", "restricted", "left", "kicked"):
            raise TelegramUncertain("Нет подтверждения статуса курьера от Telegram.")
        status = member["status"]
        return status in ("creator", "administrator", "member") or (status == "restricted" and member.get("is_member") is True)

    def order_accepted(self, order, customer_id, message_id):
        if message_id:
            try:
                self.call("editMessageReplyMarkup", {"chat_id": self.chat_id,
                          "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
            except (TelegramRejected, TelegramUncertain):
                pass
        text = f"Заказ № {order['id']} принят. Курьер: {order['courier']}."
        self.notify(self.chat_id, text)
        self.notify(customer_id, text)

    def order_completed(self, order, customer_id):
        status = "доставлен" if order["mode"] == "delivery" else "выдан"
        text = f"Заказ № {order['id']} {status}. Курьер: {order['courier']}."
        self.notify(self.chat_id, text)
        self.notify(customer_id, text)
