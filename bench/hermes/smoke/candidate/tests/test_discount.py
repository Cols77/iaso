from discount import discount


def test_large_orders_get_ten_percent_off():
    assert discount(150) == 135.0


def test_small_orders_pay_the_total():
    assert discount(50) == 50
