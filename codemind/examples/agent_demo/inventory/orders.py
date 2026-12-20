from inventory.stock import MAX_RESERVATION, reserve


def validate_quantity(qty: int) -> int:
    if qty < 1 or qty > MAX_RESERVATION:
        raise ValueError(f"quantity must be 1..{MAX_RESERVATION}")
    return qty


def place_order(stock: dict, sku: str, qty: int) -> dict:
    qty = validate_quantity(qty)
    left = reserve(stock, sku, qty)
    return {"sku": sku, "qty": qty, "left": left}


def place_orders(stock: dict, lines: list) -> list:
    return [place_order(stock, sku, qty) for sku, qty in lines]
