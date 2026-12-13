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
            db.execute("""CREATE TABLE IF NOT EXISTS orders (
                id TEXT PRIMARY KEY, user_id INTEGER NOT NULL, request_key TEXT NOT NULL,
                request_json TEXT NOT NULL, payload TEXT NOT NULL, status TEXT NOT NULL,
                message_id INTEGER, created REAL NOT NULL, courier TEXT,
                UNIQUE(user_id, request_key))""")
            db.execute("CREATE INDEX IF NOT EXISTS orders_user_date ON orders(user_id, created)")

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
        return order

    def list_for(self, user_id):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM orders WHERE user_id=? AND status != 'failed' ORDER BY created DESC LIMIT 100",
                              (user_id,)).fetchall()
        return [self.public(row) for row in rows]

    def submit(self, user, payload, request_key):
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
                if row["status"] in ("sent", "accepted"):
                    return self.public(row)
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
                db.execute("INSERT INTO orders VALUES (?, ?, ?, ?, ?, 'sending', NULL, ?, NULL)",
                           (order["id"], user["id"], request_key, canonical,
                            json.dumps(order, ensure_ascii=False), now))
        try:
            message_id = self.gateway.send_order(order, user)
        except TelegramRejected as exc:
            with self.connect() as db:
                db.execute("UPDATE orders SET status='failed' WHERE id=?", (order["id"],))
            raise OrderError(str(exc), 502) from None
        except TelegramUncertain:
            with self.connect() as db:
                db.execute("UPDATE orders SET status='uncertain' WHERE id=? AND courier IS NULL", (order["id"],))
                row = db.execute("SELECT * FROM orders WHERE id=?", (order["id"],)).fetchone()
            if row["status"] == "accepted":
                return self.public(row)
            raise OrderError(f"Telegram не подтвердил отправку заказа № {order['id']}. Проверьте чат бота и уточните у магазина; не оформляйте повторно.", 409) from None
        with self.connect() as db:
            db.execute("UPDATE orders SET status=CASE WHEN courier IS NULL THEN 'sent' ELSE 'accepted' END, message_id=? WHERE id=?", (message_id, order["id"]))
        # A blocked private chat must not lose an order already delivered to staff.
        notified = self.gateway.notify(user["id"],
            f"Заказ № {order['id']} передан магазину.\n"
            + "\n".join(f"{p['name']} × {p['quantity']}" for p in order["items"])
            + f"\nИтого: {order['amount']} ₽. Не оплачен.\n"
            + f"{order['fulfillment']}. {order['address']}")
        with self.connect() as db:
            row = db.execute("SELECT * FROM orders WHERE id=?", (order["id"],)).fetchone()
        return dict(self.public(row), customerNotified=notified)

    def accept(self, order_id, courier, message_id):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
            if not row or row["status"] not in ("sent", "sending", "uncertain"):
                return None
            if row["message_id"] is not None and row["message_id"] != message_id:
                return None
            db.execute("UPDATE orders SET status='accepted', courier=?, message_id=? WHERE id=?", (courier, message_id, order_id))
        return row["user_id"]
