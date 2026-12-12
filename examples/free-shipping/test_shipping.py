from shipping import price_with_shipping, shipping_fee


def test_over_100_ships_free():
    assert shipping_fee(100.01) == 0.0


def test_exactly_100_pays_shipping():
    assert shipping_fee(100.00) == 4.90


def test_small_order_pays_shipping():
    assert price_with_shipping(20.00) == 24.90
