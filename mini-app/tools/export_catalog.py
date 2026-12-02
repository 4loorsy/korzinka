"""Export products and delivery tariffs without importing or starting the bot."""
import ast
import json
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
SOURCE = APP.parent / "Код для запуска.py"
tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
assignments = {
    node.targets[0].id: node.value
    for node in tree.body
    if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)
}

# Show a cross-section of the existing catalog before the category sort.
FEATURED_PREFIXES = (
    "Томаты сливовидные", "Молоко «Простоквашино»", "Хлеб зерновой", "Форель охлаждённая",
    "Яблоки «Гала»", "Сок «Добрый» яблочный", "Филе куриной грудки", "Морковь,",
)
featured_ids = {}
short_categories = ["Молочное", "Мясо", "Рыба", "Выпечка", "Овощи и фрукты",
                    "Бакалея", "Сладкое", "Напитки", "Кулинария", "Снеки", "Для дома"]
categories = []
products = []
for number, (category, data) in enumerate(ast.literal_eval(assignments["RAW_CATALOG"]).items()):
    category_id = f"c{number}"
    categories.append({"id": category_id, "name": category, "short": short_categories[number]})
    for subcategory, items in data["subcategories"].items():
        for label, invoice_name, price, price_id in items:
            title = label.rsplit(" — ", 1)[0]
            text, _, suffix = title.rpartition(", ")
            has_size = bool(suffix and suffix[0].isdigit() and any(
                suffix.endswith(unit) for unit in ("кг", "г", "л", "мл", "шт.")
            ))
            for prefix in FEATURED_PREFIXES:
                if title.startswith(prefix):
                    featured_ids.setdefault(prefix, price_id)
                    break
            products.append({
                "id": price_id, "category": category_id, "group": subcategory,
                "name": text if has_size else title, "size": suffix if has_size else "",
                "price": price, "invoice": invoice_name,
            })

rates = []
for option in assignments["shipping_options"].elts:
    option_id, title = [ast.literal_eval(entry.value) for entry in option.func.value.keywords]
    amount = option.args[0].args[1]
    if not isinstance(amount, ast.BinOp) or not isinstance(amount.op, ast.Mult):
        raise ValueError("Unexpected delivery price expression")
    kopecks = ast.literal_eval(amount.left) * ast.literal_eval(amount.right)
    rates.append({"id": option_id, "title": title, "price": kopecks // 100})

catalog = {"categories": categories, "products": products, "rates": rates,
           "featured": [featured_ids[prefix] for prefix in FEATURED_PREFIXES if prefix in featured_ids]}
(APP / "catalog.js").write_text(
    "window.KORZINKA_CATALOG = " + json.dumps(catalog, ensure_ascii=False, indent=2) + ";\n",
    encoding="utf-8",
)
print(f"{len(products)} продуктов, {len(categories)} категорий, {len(rates)} тарифа")
