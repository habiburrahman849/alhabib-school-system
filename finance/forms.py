from django import forms
from django.utils import timezone

from .models import BankAccount, ExpenseCategory, PaymentMode
from .money import ZERO
from .selectors import bank_accounts, expense_categories, payroll_staff


def dates():
    return forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'})


class MonthField(forms.DateField):
    widget = forms.DateInput(format='%Y-%m', attrs={'type': 'month'})

    def __init__(self, **kwargs):
        super().__init__(input_formats=('%Y-%m', '%Y-%m-%d'), **kwargs)

    def clean(self, value):
        parsed = super().clean(value)
        return parsed.replace(day=1) if parsed else None


def amount_input(*, min_value=ZERO, required=True, **kwargs):
    return forms.DecimalField(max_digits=12, decimal_places=2, min_value=min_value, required=required, **kwargs)


class PaymentForm(forms.Form):
    payment_mode = forms.ChoiceField(choices=PaymentMode.choices, initial=PaymentMode.CASH)
    bank_account = forms.ModelChoiceField(queryset=bank_accounts(active_only=True), required=False)


class ExpenseForm(PaymentForm):
    expense_date = forms.DateField(initial=timezone.localdate, widget=dates())
    category = forms.ModelChoiceField(queryset=expense_categories(active_only=True))
    amount = amount_input()
    description = forms.CharField(max_length=2000, widget=forms.Textarea(attrs={'rows': 3}))
    voucher_no = forms.CharField(label='Voucher no.', max_length=60, required=False)
    field_order = ('expense_date', 'category', 'amount', 'description', 'voucher_no', 'payment_mode', 'bank_account')


class SalaryForm(PaymentForm):
    staff = forms.ModelChoiceField(queryset=payroll_staff(), label='Staff member')
    month = MonthField(initial=timezone.localdate)
    payment_date = forms.DateField(initial=timezone.localdate, widget=dates())
    deductions = amount_input(required=False, initial=ZERO)
    field_order = ('staff', 'month', 'payment_date', 'deductions', 'payment_mode', 'bank_account')


class CancellationForm(forms.Form):
    reason = forms.CharField(max_length=1000, widget=forms.Textarea(attrs={'rows': 3}))


class LedgerFilter(forms.Form):
    start = forms.DateField(label='From', required=False, widget=dates())
    end = forms.DateField(label='To', required=False, widget=dates())
    mode = forms.ChoiceField(choices=(('', 'Cash and bank'), ('Cash', 'Cash'), ('Bank', 'Bank')), required=False)
    bank_account = forms.ModelChoiceField(queryset=bank_accounts(), required=False, empty_label='All bank accounts')

    def clean(self):
        data = super().clean()
        start, end = data.get('start'), data.get('end')
        if start and end and start > end:
            self.add_error('end', 'Choose an end date on or after the start date.')
        return data


class BankAccountForm(forms.ModelForm):
    class Meta:
        model = BankAccount
        fields = ('bank_name', 'account_title', 'account_no', 'opening_balance', 'is_active')
        labels = {'account_no': 'Account no.'}


class ExpenseCategoryForm(forms.ModelForm):
    class Meta:
        model = ExpenseCategory
        fields = ('name', 'is_active')
