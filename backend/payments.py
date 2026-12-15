import json
import sqlite3

from .orders import OrderError
from .telegram import TelegramRejected, TelegramUncertain

PREFIX = "mini_order:"


class MiniPayments:
    def __init__(self, orders, provider_token):
        self.orders = orders
        self.provider_token = provider_token

    @property
    def enabled(self):
        return ":TEST:" in self.provider_token

    def open(self, user, payload, request_key):
        order = self.orders.submit(user, payload, request_key, invoice=True)
        if order["status"] != "awaiting_payment":
            return {"order": order}
        if order.get("paymentPending"):
            return {"order": order}
        try:
            url = self.orders.gateway.call("createInvoiceLink", {
                "title": f"Корзинка • заказ № {order['id']}",
                "description": "Тестовая оплата заказа. Списания не будет. " + order["fulfillment"],
                "payload": PREFIX + order["id"],
                "provider_token": self.provider_token,
                "currency": "RUB",
                "prices": [{"label": "Товары", "amount": order["subtotal"] * 100}] +
                          ([{"label": "Доставка", "amount": order["shipping"] * 100}] if order["shipping"] else []),
            })
        except (TelegramRejected, TelegramUncertain):
            raise OrderError("Не удалось открыть тестовый счёт Telegram. Попробуйте позже.", 502) from None
        if not isinstance(url, str) or not url.startswith("https://t.me/"):
            raise OrderError("Не удалось получить ссылку на счёт Telegram.", 502)
        return {"order": order, "invoiceUrl": url}

    def matching_order(self, db, payload, user_id, currency, amount):
        if currency != "RUB" or not payload.startswith(PREFIX):
            raise OrderError("Счёт не найден.")
        row = db.execute("SELECT * FROM orders WHERE id=? AND user_id=?",
                         (payload[len(PREFIX):], user_id)).fetchone()
        if not row or json.loads(row["payload"])["amount"] * 100 != amount:
            raise OrderError("Счёт не принадлежит этому аккаунту или сумма изменилась.")
        return row

    def authorize(self, query):
        if not self.enabled:
            raise OrderError("Тестовая оплата сейчас недоступна.")
        with self.orders.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.matching_order(db, query.invoice_payload, query.from_user.id, query.currency, query.total_amount)
            if row["status"] != "awaiting_payment" or row["payment_query"] not in (None, query.id):
                raise OrderError("Этот счёт уже оплачен или проверяется. Посмотрите статус заказа.")
            db.execute("UPDATE orders SET payment_query=? WHERE id=?", (query.id, row["id"]))

    def confirm(self, user_id, payment):
        charge = payment.telegram_payment_charge_id
        if not charge:
            raise OrderError("Telegram не прислал номер платежа.")
        with self.orders.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self.matching_order(db, payment.invoice_payload, user_id, payment.currency, payment.total_amount)
            if row["payment_charge"] == charge:
                return self.orders.public(row)
            if row["status"] != "awaiting_payment" or not row["payment_query"]:
                raise OrderError("Для этого заказа уже обработан другой платёж или нет подтверждённого счёта.", 409)
            order = json.loads(row["payload"])
            order["paymentStatus"] = "test_paid"
            user = json.loads(row["customer_json"])
            try:
                db.execute("UPDATE orders SET payload=?, payment_charge=?, status=? WHERE id=?",
                           (json.dumps(order, ensure_ascii=False), charge,
                            "sent" if order["mode"] == "pickup" else "sending", order["id"]))
            except sqlite3.IntegrityError:
                raise OrderError("Этот платёж уже обработан.", 409) from None
        return self.orders.dispatch(order, user)
