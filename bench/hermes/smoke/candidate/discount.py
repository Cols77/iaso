"""Order discounts."""


def discount(total: float) -> float:
    """The amount to charge for an order of ``total``: 10% off large orders."""
    if total > 100:
        return round(total * 0.9, 2)
    return round(total, 2)
