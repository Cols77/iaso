"""A tiny price function: orders over EUR 100 ship free."""

FREE_SHIPPING_ABOVE = 100.00
SHIPPING_FEE = 4.90


def shipping_fee(order_total: float) -> float:
    """Shipping fee in EUR for an order whose goods cost `order_total` EUR."""
    return 0.0 if order_total > FREE_SHIPPING_ABOVE else SHIPPING_FEE


def price_with_shipping(order_total: float) -> float:
    return round(order_total + shipping_fee(order_total), 2)
