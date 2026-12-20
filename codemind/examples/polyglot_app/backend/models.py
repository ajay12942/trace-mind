ITEMS = {1: {"id": 1, "name": "lamp", "price": 30}}


def get_item(item_id: int) -> dict:
    if item_id not in ITEMS:
        raise KeyError(item_id)
    return ITEMS[item_id]


def list_items() -> list:
    return sorted(ITEMS.values(), key=lambda i: i["id"])
