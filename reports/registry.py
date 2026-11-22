from dataclasses import dataclass


@dataclass(frozen=True)
class Report:
    key: str
    title: str
    columns: tuple
    filters: dict
    query: object


registry = {}


def register(key, title, filter_fields, *, columns):
    def decorate(query):
        if key in registry:
            raise ValueError(f'Duplicate report: {key}')
        registry[key] = Report(key, title, columns, filter_fields, query)
        return query
    return decorate