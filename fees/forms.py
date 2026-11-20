from django import forms
from django.utils import timezone

from academics.models import SchoolClass, Section
from finance.forms import MonthField, PaymentForm, amount_input, dates

from .models import FeeHead, FeeStructure, StudentConcession
from .selectors import enrollments, fee_heads


class SearchForm(forms.Form):
    q = forms.CharField(label='Find student', max_length=150, required=False, widget=forms.TextInput(
        attrs={'type': 'search', 'placeholder': 'Registration no., name, or guardian CNIC'},
    ))


class ReceiptForm(PaymentForm):
    invoice_ids = forms.MultipleChoiceField(label='Invoices to pay', required=True)
    remarks = forms.CharField(max_length=1000, required=False, widget=forms.Textarea(attrs={'rows': 2}))

    def __init__(self, data=None, *, invoices):
        if data is not None:
            data = data.copy()
            selected = set(data.getlist('invoice_ids'))
            for invoice in invoices:
                if str(invoice.pk) not in selected:
                    data.pop(f'amount_{invoice.pk}', None)
        super().__init__(data)
        self.fields['invoice_ids'].choices = [(str(invoice.pk), str(invoice)) for invoice in invoices]
        for invoice in invoices:
            self.fields[f'amount_{invoice.pk}'] = amount_input(
                label=f'Amount for {invoice}', required=False, initial=invoice.balance,
            )

    def clean(self):
        data = super().clean()
        for pk in data.get('invoice_ids', []):
            field = f'amount_{pk}'
            if data.get(field) is None and field not in self.errors:
                self.add_error(field, 'Enter an amount for this invoice.')
        return data


class GenerationForm(forms.Form):
    month = MonthField(initial=timezone.localdate)


class DuesFilter(forms.Form):
    school_class = forms.ModelChoiceField(queryset=SchoolClass.objects.all(), label='Class', required=False,
                                          empty_label='All classes')
    section = forms.ModelChoiceField(queryset=Section.objects.select_related('school_class'), required=False,
                                     empty_label='All sections')
    month = MonthField(required=False)
    status = forms.ChoiceField(required=False, choices=(('', 'All outstanding'), ('Overdue', 'Overdue'),
                                                       ('Partial', 'Partial'), ('Pending', 'Pending')))


class FeeHeadForm(forms.ModelForm):
    class Meta:
        model = FeeHead
        fields = ('name', 'is_recurring')


class FeeStructureForm(forms.ModelForm):
    class Meta:
        model = FeeStructure
        fields = ('academic_year', 'school_class', 'fee_head', 'amount', 'due_day')
        labels = {'school_class': 'Class'}


class ConcessionForm(forms.ModelForm):
    enrollment = forms.ModelChoiceField(queryset=enrollments())
    from_month = MonthField()
    to_month = MonthField(required=False)

    class Meta:
        model = StudentConcession
        fields = ('enrollment', 'fee_head', 'discount_type', 'discount_value', 'from_month', 'to_month', 'reason')
        widgets = {'reason': forms.Textarea(attrs={'rows': 2})}
        help_texts = {'fee_head': 'Leave blank to apply the discount to every fee head.'}


class ManualInvoiceForm(forms.Form):
    enrollment = forms.ModelChoiceField(queryset=enrollments())
    fee_head = forms.ModelChoiceField(queryset=fee_heads())
    gross_amount = amount_input()
    due_date = forms.DateField(initial=timezone.localdate, widget=dates())

    def __init__(self, *args, student, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['enrollment'].queryset = enrollments().filter(student=student).order_by('-academic_year__start_date')
