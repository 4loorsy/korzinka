import time

from .orders import OrderError
from .telegram import TelegramUncertain


class Accounts:
    def __init__(self, orders):
        self.orders = orders

    def remember(self, user):
        now = time.time()
        with self.orders.connect() as db:
            db.execute("""INSERT INTO accounts VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(telegram_id) DO UPDATE SET first_name=excluded.first_name,
                last_name=excluded.last_name, username=excluded.username, last_seen=excluded.last_seen""",
                (user["id"], str(user.get("first_name", ""))[:64], str(user.get("last_name", ""))[:64],
                 str(user.get("username", ""))[:32], now, now))

    def require_courier(self, user):
        try:
            allowed = self.orders.gateway.is_courier(user["id"])
        except TelegramUncertain:
            raise OrderError("Не удалось проверить доступ курьера. Попробуйте ещё раз позже.", 503) from None
        if not allowed:
            raise OrderError("Доступ курьера выдаёт владелец магазина: попросите добавить вас в «Курьерский чат».", 403)

    def profile(self, user):
        self.remember(user)
        role_error = None
        try:
            self.require_courier(user)
            roles = ["customer", "courier"]
        except OrderError as exc:
            roles = ["customer"]
            if exc.status == 503:
                role_error = str(exc)
        return {"id": user["id"], "firstName": str(user.get("first_name", ""))[:64],
                "lastName": str(user.get("last_name", ""))[:64], "username": str(user.get("username", ""))[:32],
                "roles": roles, "courierAccessError": role_error}
