from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.catalog import load_catalog
from backend.orders import OrderService
from test_integration import FakeTelegram, payload, setup, signed, submit


def test_catalog_limits_and_server_prices(setup):
    app, gateway, _ = setup
    products = load_catalog()["products"]
    assert len(products) == 360
    assert len({p["id"] for p in products}) == len(products)
    client = app.test_client()
    items = [{"id": p["id"], "quantity": 99} for p in products[:25]]
    response = submit(client, payload(items=items, shippingId="instant_delivery"))
    assert response.status_code == 201
    assert response.json["order"]["amount"] == sum(p["price"] * 99 for p in products[:25]) + 100
    items.append({"id": products[25]["id"], "quantity": 1})
    assert submit(client, payload(items=items), key="limit-test-order-0002").status_code == 400
    assert len(gateway.sent) == 1


def test_rate_limit_new_orders_but_not_idempotent_retries(setup):
    app, gateway, _ = setup
    client = app.test_client()
    for number in range(10):
        assert submit(client, key=f"rate-limit-order-{number:04d}").status_code == 201
    assert submit(client, key="rate-limit-order-0010").status_code == 429
    assert submit(client, key="rate-limit-order-0000").status_code == 201
    assert len(gateway.sent) == 10
    assert submit(client, key="rate-limit-order-0010", auth=signed(43)).status_code == 201


@pytest.mark.parametrize("body", [[], None, "text", 12, {"items": [None]}])
def test_non_order_json_returns_validation_error(setup, body):
    app, _, _ = setup
    response = app.test_client().post("/api/orders", json=body, content_type="application/json",
        headers={"X-Telegram-Init-Data": signed(), "Idempotency-Key": "invalid-body-key-0001"})
    assert response.status_code == 400


def test_http_input_size_and_content_type(setup):
    app, _, _ = setup
    client = app.test_client()
    headers = {"X-Telegram-Init-Data": signed(), "Idempotency-Key": "invalid-http-key-0001"}
    assert client.post("/api/orders", data="{}", headers=headers).status_code == 415
    assert client.post("/api/orders", data="{broken", content_type="application/json", headers=headers).status_code == 400
    assert client.post("/api/orders", json={"data": "x" * 33000}, headers=headers).status_code == 413


@pytest.mark.parametrize("path", ["/.env", "/bot.py", "/backend/config.py", "/data/orders.sqlite3", "/tools/build_catalog.py", "/assets/../../.env"])
def test_private_files_cannot_be_downloaded(setup, path):
    app, _, _ = setup
    assert app.test_client().get(path).status_code == 404


def test_concurrent_database_startup_and_complete_once(tmp_path):
    catalog = load_catalog()
    gateway = FakeTelegram()
    with ThreadPoolExecutor(max_workers=4) as pool:
        services = list(pool.map(lambda _: OrderService(tmp_path, catalog, gateway), range(4)))
    service = services[0]
    order = service.submit({"id": 42}, payload(), "parallel-complete-0001")
    service.claim(order["id"], {"id": 77, "first_name": "Test"})
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda s: s.complete(order["id"], 77), services))
    assert all(o["status"] == "completed" for o in results)
    assert len(gateway.completed) == 1
