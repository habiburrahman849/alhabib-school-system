from django import forms

from academics.models import AcademicYear, SchoolClass, Section, Subject
from exams.models import Exam
from fees.models import FeeHead
from finance.models import PaymentMode
from staff.models import Staff
from students.models import Student


class FilterForm(forms.Form):
    year = forms.ModelChoiceField(queryset=AcademicYear.objects.all(), required=False)
    school_class = forms.ModelChoiceField(queryset=SchoolClass.objects.all(), required=False)
    section = forms.ModelChoiceField(queryset=Section.objects.all(), required=False)
    exam = forms.ModelChoiceField(queryset=Exam.objects.all(), required=False)
    subject = forms.ModelChoiceField(queryset=Subject.objects.all(), required=False)
    teacher = forms.ModelChoiceField(queryset=Staff.objects.all(), required=False)
    student = forms.ModelChoiceField(queryset=Student.objects.all(), required=False)
    fee_head = forms.ModelChoiceField(queryset=FeeHead.objects.all(), required=False)
    payment_mode = forms.ChoiceField(choices=[('', '---------'), *PaymentMode.choices], required=False)
    start = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    end = forms.DateField(required=False, widget=forms.DateInput(attrs={'type': 'date'}))

    def __init__(self, report, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for key in list(self.fields):
            if key not in report.filters:
                del self.fields[key]

    def clean(self):
        data = super().clean()
        if data.get('start') and data.get('end') and data['start'] > data['end']:
            self.add_error('end', 'End date must not precede start date.')
        if data.get('section') and data.get('school_class') and data['section'].school_class_id != data['school_class'].pk:
            self.add_error('section', 'Select a section belonging to the chosen class.')
        if data.get('exam') and data.get('year') and data['exam'].academic_year_id != data['year'].pk:
            self.add_error('exam', 'Select an exam belonging to the chosen year.')
        return data