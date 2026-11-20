from django import forms
from django.utils import timezone

from academics.models import AcademicYear, SchoolClass, Section
from fees.forms import SearchForm
from finance.forms import amount_input, dates
from students.forms import SectionSelect
from students.models import StudentExit

from .models import DisciplineCase, DocumentLog, Promotion
from .selectors import discipline_enrollments, document_exam_options, final_exams, student_exits


class IssueForm(forms.Form):
    document_type = forms.ChoiceField(choices=DocumentLog.Type.choices)
    exam = forms.ModelChoiceField(queryset=final_exams().none(), required=False, empty_label='Choose automatically')
    exit_entry = forms.ModelChoiceField(queryset=student_exits().none(), label='Exit to link', required=False,
                                        empty_label='Latest unlinked exit, if available')
    remarks = forms.CharField(max_length=2000, required=False, widget=forms.Textarea(attrs={'rows': 2}))
    override_file = forms.FileField(label='Principal’s written permission', required=False,
                                    widget=forms.FileInput(attrs={'accept': '.pdf,.jpg,.png'}))
    override_reason = forms.CharField(max_length=2000, required=False, widget=forms.Textarea(attrs={'rows': 2}))

    def __init__(self, *args, student, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['exam'].queryset = document_exam_options(student, include_results=True)
        self.fields['exam'].help_text = 'For a mark sheet or roll number slip.'
        self.fields['exit_entry'].queryset = student_exits(student)
        self.fields['override_file'].help_text = 'PDF, JPG, or PNG up to 5 MB.'


class HistoryFilter(SearchForm):
    document_type = forms.ChoiceField(choices=(('', 'All documents'), *DocumentLog.Type.choices), required=False)
    overridden = forms.ChoiceField(label='Dues override', choices=(('', 'All issues'), ('yes', 'Overrides only'),
                                                                    ('no', 'Standard issues')), required=False)
    start = forms.DateField(label='From', required=False, widget=dates())
    end = forms.DateField(label='To', required=False, widget=dates())


class CaseForm(forms.Form):
    enrollment = forms.ModelChoiceField(queryset=discipline_enrollments(None, True).none())
    case_date = forms.DateField(initial=timezone.localdate, widget=dates())
    description = forms.CharField(max_length=4000, widget=forms.Textarea(attrs={'rows': 3}))
    fine_amount = amount_input(required=False)
    action_taken = forms.CharField(max_length=2000, required=False, widget=forms.Textarea(attrs={'rows': 2}))

    def __init__(self, *args, user, is_admin, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['enrollment'].queryset = discipline_enrollments(user, is_admin).order_by('-academic_year__start_date',
                                                                                         'student__first_name', 'pk')
        if not is_admin:
            self.fields['fine_amount'].label = 'Proposed fine (PKR)'
            del self.fields['action_taken']


class CaseFilter(SearchForm):
    status = forms.ChoiceField(choices=(('', 'All statuses'), *DisciplineCase.Status.choices), required=False)


class CaseReviewForm(forms.Form):
    action = forms.ChoiceField(choices=())
    fine_amount = amount_input(required=False)
    action_taken = forms.CharField(max_length=2000, required=False, widget=forms.Textarea(attrs={'rows': 3}))

    def __init__(self, *args, case, **kwargs):
        super().__init__(*args, **kwargs)
        if case.status == DisciplineCase.Status.PROPOSED:
            self.fields['action'].choices = [('verify', 'Verify'), ('reject', 'Reject')]
            self.initial['fine_amount'] = case.fine_amount
        elif case.status == DisciplineCase.Status.VERIFIED:
            self.fields['action'].choices = [('resolve', 'Resolve')]
            del self.fields['fine_amount']
        self.initial['action_taken'] = case.action_taken


class PromotionFilter(forms.Form):
    year = forms.ModelChoiceField(queryset=AcademicYear.objects.order_by('-start_date'), label='Academic year')
    school_class = forms.ModelChoiceField(queryset=SchoolClass.objects.all(), label='Class')
    exam = forms.ModelChoiceField(queryset=final_exams(), label='Final exam')

    def clean(self):
        data = super().clean()
        if data.get('year') and data.get('exam') and data['exam'].academic_year_id != data['year'].pk:
            self.add_error('exam', 'Choose a Final Term exam for the selected year.')
        return data


class ApprovalForm(forms.Form):
    decision = forms.ChoiceField(choices=Promotion.Decision.choices)
    to_class = forms.ModelChoiceField(queryset=SchoolClass.objects.filter(is_active=True), label='Destination class',
                                      required=False)
    to_section = forms.ModelChoiceField(queryset=Section.objects.filter(is_active=True).select_related('school_class'),
                                        label='Destination section', widget=SectionSelect, required=False)
    exam = forms.ModelChoiceField(queryset=final_exams().none(), label='Final exam', required=False)
    remarks = forms.CharField(max_length=2000, required=False, widget=forms.Textarea(attrs={'rows': 2}))

    def __init__(self, *args, enrollment, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['exam'].queryset = final_exams(enrollment.academic_year)


class ExitFilter(SearchForm):
    exit_type = forms.ChoiceField(choices=(('', 'All exit types'), *StudentExit.Type.choices), required=False)
