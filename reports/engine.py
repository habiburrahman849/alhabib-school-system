from decimal import Decimal

from . import catalog  # Register built-in definitions.
from .registry import registry


def dataframe(key, filters):
    import pandas as pd

    report = registry[key]
    rows = report.query(filters).values(*report.columns)
    frame = pd.DataFrame.from_records(rows, columns=report.columns, coerce_float=False)
    if key == 'daily_expense_pivot':
        if frame.empty:
            return pd.DataFrame(columns=['expense_date'])
        frame = frame.pivot(index='expense_date', columns='category__name', values='total')
        frame = frame.fillna(Decimal('0.00')).reset_index(allow_duplicates=True)
        frame.columns.name = None
    elif key == 'staff_attendance_ranking':
        frame.insert(0, 'rank', range(1, len(frame) + 1))
    return frame