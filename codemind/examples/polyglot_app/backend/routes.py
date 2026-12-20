from backend.models import get_item, list_items

ROUTES = {}


def route(path):
    def register(fn):
        ROUTES[path] = fn
        return fn
    return register


@route("/api/items")
def items_endpoint() -> dict:
    return {"items": list_items()}


@route("/api/items/<id>")
def item_endpoint(item_id: str) -> dict:
    return get_item(int(item_id))


def render_price(item: dict) -> str:
    return f"{item['price']:.2f} EUR"
