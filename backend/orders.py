import json
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager

from .catalog import build_order
from .telegram import TelegramRejected, TelegramUncertain


class OrderError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class OrderService:
    def __init__(self, data_dir, catalog, gateway):
        self.path = data_dir / "orders.sqlite3"
        self.catalog, self.gateway = catalog, gateway
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS orders (
                id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, request_key TEXT NOT NULL,
                request_json TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL,
                message_id INTEGER, created REAL NOT NULL, courier TEXT,
                UNIQUE(user_id, request_key))""")
            db.execute("CREATE INDEX IF NOT EXISTS orders_user_date ON orders(user_id, created)")
            columns = {row[1] for row in db.execute("PRAGMA table_info(orders)")}
            for name, definition in (("courier_id", "INTEGER"), ("completed", "REAL"),
                                     ("customer_json", "TEXT NOT NULL DEFAULT '{}'"),
                                     ("payment_query", "TEXT"), ("payment_charge", "TEXT")):
                if name not in columns:
                    db.execute(f"ALTER TABLE orders ADD COLUMN {name} {definition}")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS orders_charge ON orders(payment_charge) WHERE payment_charge IS NOT NULL")
            db.execute("CREATE INDEX IF NOT EXISTS orders_courier ON orders(courier_id, status)")
            db.execute("""CREATE TABLE IF NOT EXISTS accounts (
                telegram_id INTEGER PRIMARY KEY, first_name TEXT NOT NULL, last_name TEXT NOT NULL,
                username TEXT NOT NULL, created REAL NOT NULL, last_seen REAL NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS mini_reviews (
                user_id INTEGER PRIMARY KEY, rating INTEGER NOT NULL, text TEXT NOT NULL, status TEXT NOT NULL)""")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def public(row):
        order = json.loads(row["payload"])
        order.update(status=row["status"], accepted=bool(row["courier"]), courier=row["courier"])
        if row["status"] == "awaiting_payment" and row["payment_query"]:
            order["paymentPending"] = True
        order["completedAt"] = int(row["completed"] * 1000) if row["completed"] else None
        return order

    def list_for(self, user_id):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM orders WHERE user_id=? AND status NOT IN ('failed', 'awaiting_payment') ORDER BY created DESC LIMIT 100",
                              (user_id,)).fetchall()
        return [self.public(row) for row in rows]

    def get_for(self, user_id, order_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM orders WHERE user_id=? AND id=?", (user_id, order_id)).fetchone()
        if not row:
            raise OrderError("Заказ не найден.", 404)
        return self.public(row)

    def submit(self, user, payload, request_key, invoice=False):
        if not isinstance(request_key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{16,80}", request_key):
            raise OrderError("Некорректный ключ заказа.")
        try:
            validated = build_order(payload, self.catalog)
        except ValueError as exc:
            raise OrderError(str(exc)) from None
        canonical = json.dumps(validated, sort_keys=True, ensure_ascii=False)
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM orders WHERE user_id=? AND request_key=?",
                             (user["id"], request_key)).fetchone()
            if row:
                if row["request_json"] != canonical:
                    raise OrderError("Этот ключ уже относится к другому заказу.", 409)
                if invoice or row["status"] in ("sent", "accepted", "completed"):
                    return self.public(row)
                if row["status"] == "awaiting_payment" or row["payment_charge"]:
                    raise OrderError("У заказа уже есть счёт Telegram.", 409)
                if row["status"] in ("sending", "uncertain"):
                    raise OrderError(f"Отправка заказа № {row['id']} требует проверки. Посмотрите чат бота или уточните у магазина; не оформляйте его повторно.", 409)
                order = json.loads(row["payload"])
                db.execute("UPDATE orders SET status='sending' WHERE id=?", (row["id"],))
            else:
                recent = db.execute("SELECT COUNT(*) FROM orders WHERE user_id=? AND created>?",
                                    (user["id"], now - 300)).fetchone()[0]
                if recent >= 10:
                    raise OrderError("Слишком много заказов. Подождите пять минут.", 429)
                order = dict(validated, id=secrets.token_hex(6), date=int(now * 1000))
                db.execute("""INSERT INTO orders
                           (id, user_id, request_key, request_json, payload, status, created, customer_json)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                           (order["id"], user["id"], request_key, canonical,
                            json.dumps(order, ensure_ascii=False), "awaiting_payment" if invoice else "sending",
                            now, json.dumps(user, ensure_ascii=False)))
                if invoice:
                    return dict(order, status="awaiting_payment")
            if order["mode"] == "pickup":
                db.execute("UPDATE orders SET status='sent' WHERE id=?", (order["id"],))
        return self.dispatch(order, user)

    def dispatch(self, order, user):
        paid = order.get("paymentStatus") == "test_paid"
        if order["mode"] == "delivery":
            try:
                message_id = self.gateway.send_order(order, user)
            except TelegramRejected as exc:
                with self.connect() as db:
                    db.execute("UPDATE orders SET status=? WHERE id=?",
                               ("dispatch_failed" if paid else "failed", order["id"]))
                raise OrderError(str(exc), 502) from None
            except TelegramUncertain:
                with self.connect() as db:
                    db.execute("UPDATE orders SET status='uncertain' WHERE id=? AND courier IS NULL", (order["id"],))
                    row = db.execute("SELECT * FROM orders WHERE id=?", (order["id"],)).fetchone()
                if row["status"] in ("accepted", "completed"):
                    return self.public(row)
                raise OrderError(f"Telegram не подтвердил отправку заказа № {order['id']}. Проверьте чат бота и уточните у магазина; не оформляйте повторно.", 409) from None
            with self.connect() as db:
                db.execute("UPDATE orders SET status=CASE WHEN courier IS NULL THEN 'sent' WHEN completed IS NOT NULL THEN 'completed' ELSE 'accepted' END, message_id=? WHERE id=?", (message_id, order["id"]))
        confirmation = "оформлен на самовывоз" if order["mode"] == "pickup" else "передан магазину"
        notified = self.gateway.notify(user["id"],
            f"Заказ № {order['id']} {confirmation}.\n"
            + "\n".join(f"{p['name']} × {p['quantity']}" for p in order["items"])
            + f"\nИтого: {order['amount']} ₽. " + ("Тестовая оплата подтверждена.\n" if paid else "Не оплачен.\n")
            + f"{order['fulfillment']}. {order['address']}")
        with self.connect() as db:
            row = db.execute("SELECT * FROM orders WHERE id=?", (order["id"],)).fetchone()
        return dict(self.public(row), customerNotified=notified)

    def list_for_courier(self, user_id, scope):
        if scope not in ("available", "mine"):
            raise OrderError("Выберите доступные заказы или свои доставки.")
        with self.connect() as db:
            if scope == "available":
                rows = db.execute("SELECT * FROM orders WHERE status='sent' AND courier IS NULL AND json_extract(payload, '$.mode') IS NOT 'pickup' ORDER BY created LIMIT 100").fetchall()
            else:
                rows = db.execute("SELECT * FROM orders WHERE courier_id=? AND status IN ('accepted', 'completed') AND json_extract(payload, '$.mode') IS NOT 'pickup' ORDER BY created DESC LIMIT 100", (user_id,)).fetchall()
        return [self.for_courier(row) for row in rows]

    def for_courier(self, row):
        order = self.public(row)
        customer = json.loads(row["customer_json"])
        order["customer"] = {"name": self.display_name(customer) if customer else "Покупатель",
                             "username": customer.get("username", "")}
        return order

    @staticmethod
    def display_name(user):
        name = " ".join(str(user.get(k, ""))[:64].strip() for k in ("first_name", "last_name")).strip()
        if user.get("username"):
            name += f" (@{str(user['username'])[:32]})"
        return name or "Пользователь Telegram"

    def _assign(self, order_id, courier, courier_id=None, message_id=None, from_chat=False):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            if not row or self.public(row).get("mode") == "pickup":
                raise OrderError("Заказ не найден.", 404)
            if from_chat and row["message_id"] is not None and row["message_id"] != message_id:
                raise OrderError("Сообщение заказа не совпадает.", 409)
            if row["status"] in ("accepted", "completed") and courier_id and row["courier_id"] == courier_id:
                return row, False
            allowed = ("sent", "sending", "uncertain") if from_chat else ("sent",)
            if row["status"] not in allowed or row["courier"]:
                raise OrderError("Заказ уже принят другим курьером или недоступен. Обновите список.", 409)
            db.execute("UPDATE orders SET status='accepted', courier=?, courier_id=?, message_id=COALESCE(?, message_id) WHERE id=?",
                       (courier, courier_id, message_id, order_id))
            row = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        return row, True

    def accept(self, order_id, courier, message_id):
        """Compatibility for existing internal integrations; HTTP uses claim()."""
        try:
            row, changed = self._assign(order_id, courier, message_id=message_id, from_chat=True)
            return row["user_id"] if changed else None
        except OrderError:
            return None

    def claim(self, order_id, user, message_id=None, after_commit=None):
        row, changed = self._assign(order_id, self.display_name(user), user["id"], message_id,
                                    from_chat=message_id is not None)
        order = self.for_courier(row)
        if after_commit:
            after_commit()
        if changed:
            self.gateway.order_accepted(order, row["user_id"], row["message_id"])
        return order

    def complete(self, order_id, user_id):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM orders WHERE id=? AND courier_id=?", (order_id, user_id)).fetchone()
            if not row or self.public(row).get("mode") == "pickup":
                raise OrderError("Заказ не найден среди ваших доставок.", 404)
            if row["status"] == "completed":
                return self.for_courier(row)
            if row["status"] != "accepted":
                raise OrderError("Завершить можно только принятый заказ.", 409)
            db.execute("UPDATE orders SET status='completed', completed=? WHERE id=?", (time.time(), order_id))
            row = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        order = self.for_courier(row)
        self.gateway.order_completed(order, row["user_id"])
        return order
