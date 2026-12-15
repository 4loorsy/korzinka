from .orders import OrderError
from .telegram import TelegramRejected, TelegramUncertain


class Reviews:
    def __init__(self, orders, channel):
        self.orders = orders
        self.channel = channel

    def get(self, user_id):
        with self.orders.connect() as db:
            row = db.execute("SELECT rating, text, status FROM mini_reviews WHERE user_id = ?", (user_id,)).fetchone()
        return dict(row) if row else None

    def publish(self, user_id, payload):
        if not isinstance(payload, dict):
            raise OrderError("Заполните оценку и текст отзыва.")
        rating, value = payload.get("rating"), payload.get("text")
        if type(rating) is not int or not 1 <= rating <= 5:
            raise OrderError("Выберите оценку от 1 до 5.")
        body = value.strip() if isinstance(value, str) else ""
        if not 1 <= len(body) <= 1000 or any(
                (ord(char) < 32 and char not in "\n\r\t") or 0xD800 <= ord(char) <= 0xDFFF for char in body):
            raise OrderError("Введите от 1 до 1000 символов отзыва.")

        with self.orders.connect() as db:
            reservation = db.execute("""INSERT INTO mini_reviews (user_id, rating, text, status)
                VALUES (?, ?, ?, 'sending')
                ON CONFLICT(user_id) DO NOTHING""", (user_id, rating, body))
            if not reservation.rowcount:
                review = dict(db.execute("SELECT rating, text, status FROM mini_reviews WHERE user_id = ?",
                                         (user_id,)).fetchone())
                if review["status"] == "published":
                    return review
                raise OrderError("Публикация ещё не подтверждена. Проверьте канал отзывов или свяжитесь с магазином.", 409)

        try:
            message = self.orders.gateway.call("sendMessage", {
                "chat_id": self.channel,
                "text": f"Отзыв о Корзинке\n\n{'⭐' * rating} {rating}/5\n\n{body}",
                "link_preview_options": {"is_disabled": True},
            })
            if not isinstance(message, dict) or type(message.get("message_id")) is not int or message["message_id"] <= 0:
                raise TelegramUncertain()
        except TelegramRejected:
            with self.orders.connect() as db:
                db.execute("DELETE FROM mini_reviews WHERE user_id = ?", (user_id,))
            raise OrderError("Telegram отклонил публикацию. Попробуйте позже.", 502) from None
        except TelegramUncertain:
            raise OrderError("Telegram не подтвердил публикацию. Проверьте канал отзывов или свяжитесь с магазином.", 409) from None

        with self.orders.connect() as db:
            db.execute("UPDATE mini_reviews SET status = 'published' WHERE user_id = ?", (user_id,))
        return {"rating": rating, "text": body, "status": "published"}
