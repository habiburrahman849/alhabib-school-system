from django import forms
from django.utils import timezone

from academics.models import AcademicYear, SchoolClass, Section, Subject
from finance.forms import MonthField, dates

from .models import Exam, ExamSubject, GradingScale, WeeklyTest
from .selectors import current_year, exams


class ExamForm(forms.ModelForm):
    class Meta:
        model = Exam
        fields = ('name', 'exam_type', 'academic_year', 'start_date', 'end_date', 'is_active')
        widgets = {'start_date': dates(), 'end_date': dates()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk:
            self.fields['academic_year'].initial = current_year()


class ScheduleForm(forms.ModelForm):
    class Meta:
        model = ExamSubject
        fields = ('school_class', 'subject', 'exam_date', 'total_marks', 'pass_marks')
        widgets = {'exam_date': dates()}
        labels = {'school_class': 'Class'}


class GradingForm(forms.ModelForm):
    class Meta:
        model = GradingScale
        fields = ('grade', 'min_percent', 'max_percent', 'remarks')


class MarksForm(forms.Form):
    def __init__(self, *args, roster, marks, schedule, **kwargs):
        super().__init__(*args, **kwargs)
        self.roster = roster
        self.schedule = schedule
        for enrollment in self.roster:
            mark = marks.get(enrollment.pk)
            self.fields[f'mark_{enrollment.pk}'] = forms.DecimalField(
                label=f'Mark for {enrollment.student.full_name}', min_value=0, max_value=schedule.total_marks,
                max_digits=6, decimal_places=2, required=False, initial=mark.obtained_marks if mark else None,
            )
            self.fields[f'absent_{enrollment.pk}'] = forms.BooleanField(
                label=f'{enrollment.student.full_name} absent', required=False, initial=mark.is_absent if mark else False,
            )
        self.unexpected_rows = self.is_bound and any(
            key.startswith(('mark_', 'absent_')) and key not in self.fields for key in self.data
        )

    def clean(self):
        data = super().clean()
        rows = []
        for enrollment in self.roster:
            mark_field = f'mark_{enrollment.pk}'
            score, absent = data.get(mark_field), data.get(f'absent_{enrollment.pk}', False)
            if absent and score is not None:
                self.add_error(mark_field, 'Clear the score when marking this student absent.')
            elif absent or score is not None:
                rows.append({'enrollment': enrollment, 'subject': self.schedule.subject,
                             'obtained_marks': score, 'is_absent': absent})
        if self.is_bound and not rows and not self.errors:
            self.add_error(None, 'Enter a mark or record an absence before saving.')
        data['rows'] = rows
        return data

    def table_rows(self):
        return [(enrollment, self[f'mark_{enrollment.pk}'], self[f'absent_{enrollment.pk}']) for enrollment in self.roster]


class ClassSectionFilter(forms.Form):
    school_class = forms.ModelChoiceField(queryset=SchoolClass.objects.all(), required=False, label='Class',
                                         empty_label='All classes')
    section = forms.ModelChoiceField(queryset=Section.objects.select_related('school_class'), required=False,
                                     empty_label='All sections')


class ResultsFilter(ClassSectionFilter):
    exam = forms.ModelChoiceField(queryset=exams().filter(is_locked=True), required=False, empty_label='Latest finalized')
    field_order = ('exam', 'school_class', 'section')


class LeaderboardFilter(ClassSectionFilter):
    academic_year = forms.ModelChoiceField(queryset=AcademicYear.objects.order_by('-start_date'), required=False,
                                           empty_label='All academic years')
    week_start = forms.DateField(label='Week containing', initial=timezone.localdate, required=False, widget=dates())
    subject = forms.ModelChoiceField(queryset=Subject.objects.all(), required=False, empty_label='All subjects')
    field_order = ('week_start', 'academic_year', 'school_class', 'section', 'subject')


class WeekForm(forms.Form):
    week = forms.DateField(label='Week containing', initial=timezone.localdate, widget=dates())


class WeeklyFilter(forms.Form):
    week = forms.DateField(label='Week containing', required=False, widget=dates())
    status = forms.ChoiceField(choices=(('', 'All statuses'), *WeeklyTest.Status.choices), required=False)


class WeekGenerationForm(WeekForm):
    total_marks = forms.IntegerField(min_value=1, max_value=9999, initial=20)
    pass_marks = forms.IntegerField(min_value=0, max_value=9999, initial=8)


class RankingMonthForm(forms.Form):
    month = MonthField(initial=timezone.localdate)
