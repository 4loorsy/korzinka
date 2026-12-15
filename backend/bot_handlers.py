import logging

from .catalog import load_catalog
from .accounts import Accounts
from .orders import OrderError, OrderService
from .payments import MiniPayments, PREFIX
from .telegram import TelegramGateway

logger = logging.getLogger(__name__)


def register_mini_app_handlers(bot, settings):
    gateway = TelegramGateway(settings.bot_token, settings.orders_chat_id)
    service = OrderService(settings.data_dir, load_catalog(), gateway)
    accounts = Accounts(service)
    if settings.provider_token:
        register_payment_handlers(bot, MiniPayments(service, settings.provider_token))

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


def register_payment_handlers(bot, payments):
    @bot.pre_checkout_query_handler(func=lambda query: query.invoice_payload.startswith(PREFIX))
    def authorize(query):
        try:
            payments.authorize(query)
        except OrderError as exc:
            bot.answer_pre_checkout_query(query.id, ok=False, error_message=str(exc))
        else:
            bot.answer_pre_checkout_query(query.id, ok=True)

    @bot.message_handler(content_types=["successful_payment"],
                         func=lambda message: message.successful_payment.invoice_payload.startswith(PREFIX))
    def confirm(message):
        payment = message.successful_payment
        try:
            payments.confirm(message.from_user.id, payment)
        except OrderError as exc:
            order_id = payment.invoice_payload[len(PREFIX):]
            logger.warning("Mini App payment order %s requires review (HTTP %s)", order_id, exc.status)
            payments.orders.gateway.notify(message.from_user.id,
                f"Платёж по заказу № {order_id} требует проверки. Свяжитесь с магазином перед повторной оплатой.")
