from django.contrib import messages
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from accounts.access import admin_required
from finance.exceptions import FinanceError
from finance.forms import CancellationForm
from finance.ui import bind_error, context, page_for, render_form

from .forms import (
    ConcessionForm, DuesFilter, FeeHeadForm, FeeStructureForm, GenerationForm, ManualInvoiceForm, ReceiptForm, SearchForm,
)
from .models import FeeHead, FeeStructure, StudentConcession
from .selectors import (
    admission_plan, concessions, fee_heads, fee_structures, invoices, outstanding_invoices, receipt_items,
    receipts, school_letterhead, students,
)
from .services import (
    add_manual_invoice, cancel_invoice, cancel_receipt, create_receipt, generate_admission_invoices,
    generate_monthly_invoices, invoice_balance, invoice_status, save_fee_setup, student_dues,
)


@admin_required
@require_GET
def collect(request):
    search = SearchForm(request.GET or None)
    query = search.cleaned_data['q'] if search.is_valid() else ''
    return render(request, 'fees/collect.html', {
        **context('Collect Fee & Receipts', 'fees:collect'), 'search': search,
        'page': page_for(request, students(query)), 'recent_receipts': receipts()[:5],
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def student_account(request, pk):
    student = get_object_or_404(students(), pk=pk)
    today = timezone.localdate()
    fees = list(outstanding_invoices(student_id=pk, today=today))
    form = ReceiptForm(request.POST if request.method == 'POST' else None, invoices=fees)
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        by_id = {str(fee.pk): fee for fee in fees}
        items = [(by_id[key], data[f'amount_{key}']) for key in data['invoice_ids']]
        try:
            saved = create_receipt(student, items, data['payment_mode'], data['bank_account'], request.user, data['remarks'])
        except FinanceError as error:
            bind_error(form, error)
        else:
            messages.success(request, f'Receipt {saved.receipt_no} recorded.')
            return redirect('fees:receipt', pk=saved.pk)
    selected = set(form['invoice_ids'].value() or [])
    return render(request, 'fees/student.html', {
        **context('Student Fee Account', 'fees:collect'), 'student': student, 'form': form,
        'due': student_dues(pk), 'has_admission_plan': admission_plan(pk) is not None,
        'rows': [(fee, invoice_status(fee, today), form[f'amount_{fee.pk}'], str(fee.pk) in selected) for fee in fees],
        'page': page_for(request, receipts().filter(student=student)),
    })


@admin_required
@require_POST
def import_admission(request, pk):
    student = get_object_or_404(students(), pk=pk)
    count = generate_admission_invoices(student, request.user)
    messages.success(request, f'Created {count} admission invoice(s).' if count else 'No new admission invoices.')
    return redirect('fees:student', pk=pk)


@admin_required
@require_http_methods(['GET', 'POST'])
def add_invoice(request, pk):
    student = get_object_or_404(students(), pk=pk)
    form = ManualInvoiceForm(request.POST if request.method == 'POST' else None, student=student)
    if request.method == 'POST' and form.is_valid():
        try:
            add_manual_invoice(**form.cleaned_data, user=request.user)
        except FinanceError as error:
            bind_error(form, error)
        else:
            messages.success(request, 'Invoice recorded.')
            return redirect('fees:student', pk=pk)
    return render_form(request, 'Add Student Invoice', 'fees:collect', form, reverse('fees:student', args=[pk]),
                       submit_label='Add invoice', description=student.full_name)


@admin_required
@require_GET
def invoice_detail(request, pk):
    fee = get_object_or_404(invoices(), pk=pk)
    return render(request, 'fees/invoice.html', {
        **context('Student Invoice', 'fees:collect'), 'fee': fee, 'balance': invoice_balance(fee),
        'status': invoice_status(fee, timezone.localdate()),
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def void_invoice(request, pk):
    fee = get_object_or_404(invoices(), pk=pk)
    back = reverse('fees:student', args=[fee.enrollment.student_id])
    form = CancellationForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            cancel_invoice(fee, form.cleaned_data['reason'], request.user)
        except FinanceError as error:
            bind_error(form, error)
        else:
            messages.success(request, 'Invoice cancelled.')
            return redirect(back)
    return render_form(request, 'Cancel Invoice', 'fees:collect', form, back, submit_label='Cancel invoice',
                       danger=True, description=f'{fee.enrollment.student.full_name} · {fee}')


@admin_required
@require_GET
def receipt_list(request):
    return render(request, 'fees/receipts.html', {
        **context('Receipts', 'fees:collect'), 'page': page_for(request, receipts()),
    })


@admin_required
@never_cache
@require_GET
def receipt_detail(request, pk, printable=False):
    receipt = get_object_or_404(receipts(), pk=pk)
    return render(request, 'fees/receipt_print.html' if printable else 'fees/receipt.html', {
        **context(receipt.receipt_no, 'fees:collect'), 'receipt': receipt, 'items': receipt_items(receipt),
        'letterhead': school_letterhead() if printable else None, 'auto_print': request.GET.get('print') == '1',
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def void_receipt(request, pk):
    receipt = get_object_or_404(receipts(), pk=pk)
    form = CancellationForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            cancel_receipt(receipt, form.cleaned_data['reason'], request.user)
        except FinanceError as error:
            bind_error(form, error)
        else:
            messages.success(request, 'Receipt cancelled. The ledger reversal and student balance are updated.')
            return redirect('fees:receipt', pk=pk)
    return render_form(request, 'Cancel Receipt', 'fees:collect', form, reverse('fees:receipt', args=[pk]),
                       submit_label='Cancel receipt', danger=True, description=receipt.receipt_no)


@admin_required
@require_http_methods(['GET', 'POST'])
def monthly(request):
    generator = GenerationForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and generator.is_valid():
        month = generator.cleaned_data['month']
        try:
            count = generate_monthly_invoices(month, request.user)
        except FinanceError as error:
            bind_error(generator, error)
        else:
            messages.success(request, f'Created {count} invoice(s) for {month:%B %Y}.')
            return redirect(f"{reverse('fees:monthly')}?month={month:%Y-%m}")
    filters = DuesFilter(request.GET or None, auto_id='filter_%s')
    data = filters.cleaned_data if filters.is_valid() else {}
    today = timezone.localdate()
    page = page_for(request, outstanding_invoices(today=today, **data))
    due_rows = [(fee, invoice_status(fee, today)) for fee in page]
    return render(request, 'fees/monthly.html', {
        **context('Monthly Invoices & Dues', 'fees:monthly'),
        'generator': generator, 'filters': filters, 'page': page, 'due_rows': due_rows,
    })


@admin_required
@require_GET
def setup(request):
    return render(request, 'fees/setup.html', {
        **context('Fee Setup & Concessions', 'fees:setup'), 'heads': fee_heads(),
        'structures': fee_structures(), 'concessions': concessions(),
    })


CONFIG = {
    'heads': (FeeHead, FeeHeadForm, fee_heads, 'fee head'),
    'structures': (FeeStructure, FeeStructureForm, fee_structures, 'fee structure'),
    'concessions': (StudentConcession, ConcessionForm, concessions, 'concession'),
}


@admin_required
@require_http_methods(['GET', 'POST'])
def edit_setup(request, kind, pk=None):
    if kind not in CONFIG:
        raise Http404
    model, form_class, selector, name = CONFIG[kind]
    entry = get_object_or_404(selector(), pk=pk) if pk is not None else None
    form = form_class(request.POST if request.method == 'POST' else None, instance=entry)
    if request.method == 'POST' and form.is_valid():
        try:
            save_fee_setup(model, form.cleaned_data, request.user, pk)
        except FinanceError as error:
            bind_error(form, error)
        else:
            messages.success(request, f'The {name} was saved.')
            return redirect('fees:setup')
    return render_form(request, f'{"Edit" if entry else "Add"} {name}', 'fees:setup', form, reverse('fees:setup'),
                       description='Changes apply when an invoice is generated.' if kind == 'concessions' else '')
