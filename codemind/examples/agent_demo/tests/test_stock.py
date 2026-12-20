from inventory.orders import place_order
from inventory.stock import reserve


def test_reserve_some():
    assert reserve({"apple": 5}, "apple", 2) == 3


def test_place_order():
    assert place_order({"apple": 5}, "apple", 1)["left"] == 4
