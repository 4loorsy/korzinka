import logging

from .catalog import load_catalog
from .accounts import Accounts
from .orders import OrderError, OrderService
from .telegram import TelegramGateway

logger = logging.getLogger(__name__)


def register_mini_app_handlers(bot, settings):
    gateway = TelegramGateway(settings.bot_token, settings.orders_chat_id)
    service = OrderService(settings.data_dir, load_catalog(), gateway)
    accounts = Accounts(service)

    @bot.callback_query_handler(func=lambda call: bool(call.data) and call.data.startswith("mini_accept|"))
    def accept(call):
        if not call.message or str(call.message.chat.id) != str(settings.orders_chat_id):
            bot.answer_callback_query(call.id, "Принимать заказы можно только в группе магазина.")
            return
        user = {"id": call.from_user.id, "first_name": call.from_user.first_name or "",
                "last_name": call.from_user.last_name or "", "username": call.from_user.username or ""}
        order_id = call.data.split("|", 1)[1]
        def acknowledge():
            try:
                bot.answer_callback_query(call.id, "Заказ принят")
            except Exception:
                logger.warning("Не удалось подтвердить callback заказа %s", order_id)
        try:
            accounts.require_courier(user)
            accounts.remember(user)
            service.claim(order_id, user, call.message.message_id, after_commit=acknowledge)
        except OrderError as exc:
            bot.answer_callback_query(call.id, str(exc)[:180], show_alert=True)
            return
