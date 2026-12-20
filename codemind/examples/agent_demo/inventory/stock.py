from inventory.errors import OutOfStock, UnknownSku

MAX_RESERVATION = 100


def available(stock: dict, sku: str) -> int:
    if sku not in stock:
        raise UnknownSku(sku)
    return stock[sku]


def reserve(stock: dict, sku: str, qty: int) -> int:
    """Reserve ``qty`` units of ``sku`` and return what is left."""
    left = available(stock, sku) - qty
    if left <= 0:  # BUG (deliberate): reserving exactly what is left should be allowed
        raise OutOfStock(f"{sku}: requested {qty}, available {stock[sku]}")
    stock[sku] = left
    return left
