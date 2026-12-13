import logging

from .catalog import load_catalog
from .orders import OrderService
from .telegram import TelegramGateway

logger = logging.getLogger(__name__)


def register_mini_app_handlers(bot, settings):
    gateway = TelegramGateway(settings.bot_token, settings.orders_chat_id)
    service = OrderService(settings.data_dir, load_catalog(), gateway)

    @bot.callback_query_handler(func=lambda call: bool(call.data) and call.data.startswith("mini_accept|"))
    def accept(call):
        if not call.message or str(call.message.chat.id) != str(settings.orders_chat_id):
            bot.answer_callback_query(call.id, "Принимать заказы можно только в группе магазина.")
            return
        courier = call.from_user.first_name or str(call.from_user.id)
        if call.from_user.username:
            courier += f" (@{call.from_user.username})"
        order_id = call.data.split("|", 1)[1]
        customer_id = service.accept(order_id, courier, call.message.message_id)
        if customer_id is None:
            bot.answer_callback_query(call.id, "Заказ уже принят или пока недоступен.")
            return
        bot.answer_callback_query(call.id, "Заказ принят")
        # Persisted status is authoritative even when a follow-up notification fails.
        try:
            bot.edit_message_reply_markup(call.message.chat.id, call.message.message_id, reply_markup=None)
            bot.send_message(settings.orders_chat_id, f"Заказ № {order_id} принят. Курьер: {courier}.")
        except Exception:
            logger.warning("Не удалось обновить сообщение принятого заказа %s", order_id)
        gateway.notify(customer_id, f"Заказ № {order_id} принят. Курьер: {courier}.")
