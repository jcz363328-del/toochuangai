"""Quantity policy for automatic replenishment recommendations only."""

import math


MINIMUM_RECOMMENDED_QUANTITY = 100
RECOMMENDED_QUANTITY_MULTIPLE = 50


def round_recommended_quantity(quantity: float) -> int:
    """Keep no-order results at zero; round positive demand up in lots of 50."""
    if quantity <= 0:
        return 0
    return max(MINIMUM_RECOMMENDED_QUANTITY,
               math.ceil(quantity / RECOMMENDED_QUANTITY_MULTIPLE) * RECOMMENDED_QUANTITY_MULTIPLE)
