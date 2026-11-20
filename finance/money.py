from decimal import Decimal, ROUND_HALF_UP

from django.db import models


ZERO = Decimal('0.00')
CENT = Decimal('0.01')
MAX_AMOUNT = Decimal('9999999999.99')


def money_field(**kwargs):
    return models.DecimalField(max_digits=12, decimal_places=2, **kwargs)


def quantize(amount):
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)
