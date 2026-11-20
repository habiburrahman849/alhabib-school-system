from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from accounts.access import admin_required

from .exceptions import FinanceError
from .forms import BankAccountForm, CancellationForm, ExpenseCategoryForm, ExpenseForm, LedgerFilter, SalaryForm
from .models import BankAccount, ExpenseCategory
from .selectors import bank_accounts, expense_categories, expenses, ledger_entries, ledger_summary, payroll_staff, salaries
from .services import cancel_outgoing, pay_salary, record_expense, save_finance_setup
from .ui import bind_error, context, page_for, render_form


@admin_required
@require_GET
def ledger(request):
    filters = LedgerFilter(request.GET or None)
    entries = ledger_entries()
    if filters.is_valid():
        keys = {'start': 'txn_date__gte', 'end': 'txn_date__lte', 'mode': 'mode', 'bank_account': 'bank_account'}
        entries = entries.filter(**{keys[key]: value for key, value in filters.cleaned_data.items() if value})
    return render(request, 'finance/ledger.html', {
        **context('Cash Ledger', 'finance:ledger'), **ledger_summary(), 'page': page_for(request, entries),
        'filters': filters,
    })


@admin_required
@require_GET
def expense_list(request):
    return render(request, 'finance/expenses.html', {
        **context('Expenses', 'finance:expenses'), 'page': page_for(request, expenses()),
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def expense_entry(request):
    form = ExpenseForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            record_expense(**form.cleaned_data, user=request.user)
        except FinanceError as error:
            bind_error(form, error)
        else:
            messages.success(request, 'Expense recorded in the ledger.')
            return redirect('finance:expenses')
    return render_form(request, 'Record Expense', 'finance:expenses', form, reverse('finance:expenses'),
                       submit_label='Record expense', payment=True)


@admin_required
@require_GET
def payroll(request):
    return render(request, 'finance/payroll.html', {
        **context('Payroll', 'finance:payroll'), 'page': page_for(request, salaries()),
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def salary_entry(request):
    form = SalaryForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            pay_salary(**form.cleaned_data, user=request.user)
        except FinanceError as error:
            bind_error(form, error)
        else:
            messages.success(request, 'Salary payment recorded in the ledger.')
            return redirect('finance:payroll')
    amounts = {pk: [str(basic), str(allowances)]
               for pk, basic, allowances in payroll_staff().values_list('pk', 'basic_salary', 'allowances')}
    return render_form(request, 'Pay Salary', 'finance:payroll', form, reverse('finance:payroll'),
                       submit_label='Record salary payment', payment=True, show_salary=True, salary_amounts=amounts)


OUTGOINGS = {
    'expenses': (expenses, 'finance:expenses', 'Expense'),
    'payroll': (salaries, 'finance:payroll', 'Salary Payment'),
}


@admin_required
@require_http_methods(['GET', 'POST'])
def void_payment(request, kind, pk):
    if kind not in OUTGOINGS:
        raise Http404
    records, route, label = OUTGOINGS[kind]
    record = get_object_or_404(records(), pk=pk)
    form = CancellationForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            cancel_outgoing(record, form.cleaned_data['reason'], request.user)
        except FinanceError as error:
            bind_error(form, error)
        else:
            messages.success(request, f'{label} cancelled and reversed in the ledger.')
            return redirect(route)
    return render_form(request, f'Cancel {label}', route, form, reverse(route),
                       submit_label=f'Cancel {label.lower()}', danger=True)


CONFIG = {
    'banks': (BankAccount, BankAccountForm, bank_accounts, 'Bank Accounts', 'Bank Account', 'finance:ledger'),
    'categories': (ExpenseCategory, ExpenseCategoryForm, expense_categories, 'Expense Categories',
                   'Expense Category', 'finance:expenses'),
}


@admin_required
@require_GET
def options(request, kind):
    if kind not in CONFIG:
        raise Http404
    _, _, selector, title, label, route = CONFIG[kind]
    return render(request, 'finance/options.html', {
        **context(title, route), 'entries': selector(), 'kind': kind, 'label': label, 'back_url': reverse(route),
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def edit_option(request, kind, pk=None):
    if kind not in CONFIG:
        raise Http404
    model, form_class, selector, _, label, route = CONFIG[kind]
    record = get_object_or_404(selector(), pk=pk) if pk is not None else None
    form = form_class(request.POST if request.method == 'POST' else None, instance=record)
    if request.method == 'POST' and form.is_valid():
        try:
            save_finance_setup(model, form.cleaned_data, request.user, pk)
        except FinanceError as error:
            bind_error(form, error)
        else:
            messages.success(request, f'{label} saved.')
            return redirect('finance:options', kind=kind)
    return render_form(request, f'{"Edit" if record else "Add"} {label}', route, form,
                       reverse('finance:options', args=[kind]))
