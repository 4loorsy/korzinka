import json

from .config import ROOT


def load_catalog():
    source = (ROOT / "mini-app" / "catalog.js").read_text(encoding="utf-8")
    return json.loads(source.removeprefix("window.KORZINKA_CATALOG = ").strip().removesuffix(";"))


def build_order(payload, catalog):
    if not isinstance(payload, dict):
        raise ValueError("Некорректный заказ.")
    raw_items = payload.get("items")
    if not isinstance(raw_items, list) or not 1 <= len(raw_items) <= 25:
        raise ValueError("В заказе должно быть от 1 до 25 разных товаров.")
    by_id = {p["id"]: p for p in catalog["products"]}
    seen, items = set(), []
    for item in raw_items:
        if not isinstance(item, dict):
            raise ValueError("Некорректный товар.")
        product_id, qty = item.get("id"), item.get("quantity")
        if not isinstance(product_id, str) or product_id not in by_id or product_id in seen:
            raise ValueError("Обновите каталог: товар не найден или повторяется.")
        if type(qty) is not int or not 1 <= qty <= 99:
            raise ValueError("Количество товара должно быть от 1 до 99.")
        seen.add(product_id)
        product = by_id[product_id]
        items.append({"id": product_id, "name": product["invoice"], "quantity": qty,
                      "price": product["price"]})
    mode = payload.get("mode")
    if mode not in ("delivery", "pickup"):
        raise ValueError("Выберите доставку или самовывоз.")
    rate, address = None, ""
    if mode == "delivery":
        rate = next((r for r in catalog["rates"] if r["id"] == payload.get("shippingId")), None)
        if rate is None:
            raise ValueError("Выберите тариф доставки.")
        parts = payload.get("address")
        if not isinstance(parts, dict):
            raise ValueError("Укажите адрес доставки.")
        clean = {}
        for name, maximum in (("postal", 6), ("city", 80), ("street", 160)):
            value = parts.get(name, "")
            if not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 for c in value):
                raise ValueError("Проверьте адрес доставки.")
            clean[name] = value.strip()
        if not clean["city"] or not clean["street"]:
            raise ValueError("Укажите город, улицу и дом.")
        if clean["postal"] and (len(clean["postal"]) != 6 or not clean["postal"].isascii() or not clean["postal"].isdigit()):
            raise ValueError("Индекс должен состоять из шести цифр.")
        address = ", ".join(v for v in clean.values() if v)
    subtotal = sum(p["price"] * p["quantity"] for p in items)
    return {"items": items, "mode": mode, "fulfillment": rate["title"] if rate else "Самовывоз",
            "address": address, "subtotal": subtotal, "shipping": rate["price"] if rate else 0,
            "amount": subtotal + (rate["price"] if rate else 0), "paymentStatus": "unpaid"}
