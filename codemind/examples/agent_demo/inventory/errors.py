class OutOfStock(Exception):
    """Raised when a reservation cannot be satisfied."""


class UnknownSku(KeyError):
    """Raised for a SKU that is not in the catalogue."""
