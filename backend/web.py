from flask import Flask, g, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException

from .auth import validate_init_data
from .accounts import Accounts
from .catalog import load_catalog
from .config import ROOT, Settings
from .orders import OrderError, OrderService
from .reviews import Reviews
from .payments import MiniPayments
from .telegram import TelegramGateway


def create_app(settings=None, gateway=None):
    settings = settings or Settings.from_env()
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 32 * 1024
    service = OrderService(settings.data_dir, load_catalog(), gateway or TelegramGateway(
        settings.bot_token, settings.orders_chat_id))
    app.extensions["orders"] = service
    accounts = Accounts(service)
    reviews = Reviews(service, settings.reviews_channel)
    payments = MiniPayments(service, settings.provider_token)

    def trusted_origin():
        origin = request.headers.get("Origin", "")
        return origin in settings.allowed_origins or origin == request.host_url.rstrip("/")

    @app.before_request
    def authenticate():
        if request.path.startswith("/api/"):
            if request.headers.get("Origin") and not trusted_origin():
                return jsonify(error="Этот сайт не подключён к магазину."), 403
            if request.method == "OPTIONS":
                return "", 204
            try:
                g.user = validate_init_data(request.headers.get("X-Telegram-Init-Data", ""),
                                            settings.bot_token, settings.init_data_max_age)
            except ValueError as exc:
                return jsonify(error=str(exc)), 401

    @app.after_request
    def headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
            if request.headers.get("Origin") and trusted_origin():
                response.headers["Access-Control-Allow-Origin"] = request.headers["Origin"]
                response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
                response.headers["Access-Control-Allow-Headers"] = "Content-Type, X-Telegram-Init-Data, Idempotency-Key"
                response.headers["Access-Control-Max-Age"] = "600"
                response.vary.add("Origin")
        return response

    @app.errorhandler(OrderError)
    def order_error(exc):
        return jsonify(error=str(exc)), exc.status

    @app.errorhandler(HTTPException)
    def http_error(exc):
        return jsonify(error="Некорректный запрос."), exc.code

    @app.get("/healthz")
    def health():
        return jsonify(ok=True)

    @app.get("/api/orders")
    def orders():
        return jsonify(orders=service.list_for(g.user["id"]))

    @app.get("/api/me")
    def profile():
        account = accounts.profile(g.user)
        account["testPayments"] = payments.enabled
        account["review"] = reviews.get(g.user["id"])
        return jsonify(account=account)

    @app.post("/api/reviews")
    def publish_review():
        if not request.is_json:
            return jsonify(error="Ожидается JSON."), 415
        return jsonify(review=reviews.publish(g.user["id"], request.get_json()))

    @app.get("/api/courier/orders")
    def courier_orders():
        accounts.require_courier(g.user)
        return jsonify(orders=service.list_for_courier(g.user["id"], request.args.get("scope", "available")))

    @app.post("/api/courier/orders/<order_id>/accept")
    def accept(order_id):
        accounts.require_courier(g.user)
        accounts.remember(g.user)
        return jsonify(order=service.claim(order_id, g.user))

    @app.post("/api/courier/orders/<order_id>/complete")
    def complete(order_id):
        accounts.require_courier(g.user)
        return jsonify(order=service.complete(order_id, g.user["id"]))

    @app.get("/api/orders/<order_id>")
    def order_status(order_id):
        return jsonify(order=service.get_for(g.user["id"], order_id))

    @app.post("/api/orders")
    def submit():
        if not request.is_json:
            return jsonify(error="Ожидается JSON."), 415
        accounts.remember(g.user)
        key = request.headers.get("Idempotency-Key")
        payload = request.get_json()
        if payments.enabled:
            if not isinstance(payload, dict) or payload.get("paymentFlow") != "telegram":
                return jsonify(error="Переоткройте мини-апку в Telegram для оплаты заказа."), 409
            return jsonify(payments.open(g.user, payload, key)), 201
        order = service.submit(g.user, payload, key)
        return jsonify(order=order), 201

    @app.get("/")
    def index():
        return send_from_directory(ROOT / "mini-app", "index.html")

    @app.get("/<path:filename>")
    def assets(filename):
        # Only public build files are exposed, never bot.py, SQLite or .env.
        if filename not in {"app.js", "catalog.js", "config.js", "styles.css"} and not filename.startswith("assets/"):
            return jsonify(error="Страница не найдена."), 404
        return send_from_directory(ROOT / "mini-app", filename)

    return app
