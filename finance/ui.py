from django.core.paginator import Paginator
from django.shortcuts import render
from django.urls import reverse


TABS = (
    ('Collect Fee & Receipts', 'fees:collect'), ('Monthly Invoices & Dues', 'fees:monthly'),
    ('Fee Setup & Concessions', 'fees:setup'), ('Cash Ledger', 'finance:ledger'),
    ('Expenses', 'finance:expenses'), ('Payroll', 'finance:payroll'),
)


def context(title, active):
    return {
        'section': 'Fees & Finance', 'page_title': title,
        'finance_tabs': [{'label': label, 'url': reverse(route), 'active': route == active} for label, route in TABS],
    }


def page_for(request, records, size=25):
    return Paginator(records, size).get_page(request.GET.get('page'))


def bind_error(form, error):
    field = error.field if error.field in form.fields else None
    form.add_error(field, str(error))


def render_form(request, title, active, form, back, *, submit_label='Save', **kwargs):
    return render(request, 'finance/form.html', {
        **context(title, active), 'form': form, 'back_url': back, 'submit_label': submit_label, **kwargs,
    })
