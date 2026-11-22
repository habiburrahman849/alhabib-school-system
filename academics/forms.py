from django import forms
from django.db.models import Q

from .models import AcademicYear, ClassSubject, SchoolClass, Section, Subject


class AcademicYearForm(forms.ModelForm):
    class Meta:
        model = AcademicYear
        fields = ('year_name', 'start_date', 'end_date')
        widgets = {field: forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'})
                   for field in ('start_date', 'end_date')}

    def clean(self):
        data = super().clean()
        start, end = data.get('start_date'), data.get('end_date')
        if start and end and end < start:
            self.add_error('end_date', 'End date must be on or after the start date.')
        return data


class SchoolClassForm(forms.ModelForm):
    class Meta:
        model = SchoolClass
        fields = ('class_name', 'display_order')


class SectionForm(forms.ModelForm):
    capacity = forms.IntegerField(min_value=1, initial=40)

    class Meta:
        model = Section
        fields = ('school_class', 'section_name', 'gender_type', 'capacity')


class SubjectForm(forms.ModelForm):
    class Meta:
        model = Subject
        fields = ('subject_name', 'subject_code')


class ClassSubjectForm(forms.ModelForm):
    class Meta:
        model = ClassSubject
        fields = ('school_class', 'subject')

    def __init__(self, year, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.instance.academic_year = year
        self.fields['school_class'].queryset = SchoolClass.objects.filter(
            Q(is_active=True) | Q(pk=self.instance.school_class_id)
        )
        self.fields['subject'].queryset = Subject.objects.filter(
            Q(is_active=True) | Q(pk=self.instance.subject_id)
        ).order_by('subject_name')

    def clean(self):
        data = super().clean()
        school_class, subject = data.get('school_class'), data.get('subject')
        if school_class and subject and ClassSubject.objects.filter(
            academic_year=self.instance.academic_year, school_class=school_class, subject=subject,
        ).exclude(pk=self.instance.pk).exists():
            self.add_error('subject', 'This subject is already assigned to that class for the current year.')
        return data


class TimetableFilterForm(forms.Form):
    academic_year = forms.ModelChoiceField(queryset=AcademicYear.objects.all(), required=False)
    school_class = forms.ModelChoiceField(queryset=SchoolClass.objects.all(), required=False)
    section = forms.ModelChoiceField(queryset=Section.objects.select_related('school_class'), required=False)
    teacher = forms.ModelChoiceField(queryset=None, required=False)

    def __init__(self, *args, **kwargs):
        from staff.models import Staff
        super().__init__(*args, **kwargs)
        self.fields['teacher'].queryset = Staff.objects.filter(staff_type=Staff.Type.TEACHER)

    def clean(self):
        data = super().clean()
        school_class, section = data.get('school_class'), data.get('section')
        if school_class and section and section.school_class_id != school_class.pk:
            self.add_error('section', 'Select a section belonging to the selected class.')
        return data


class TimetablePeriodForm(forms.Form):
    period_no = forms.IntegerField(min_value=1, label='Period number')
    start_time = forms.TimeField(widget=forms.TimeInput(format='%H:%M', attrs={'type': 'time'}))
    end_time = forms.TimeField(widget=forms.TimeInput(format='%H:%M', attrs={'type': 'time'}))
    is_break = forms.BooleanField(required=False)

    def clean(self):
        data = super().clean()
        if data.get('start_time') and data.get('end_time') and data['end_time'] <= data['start_time']:
            self.add_error('end_time', 'End time must be after start time.')
        return data


class TimetableSlotForm(forms.Form):
    day = forms.ChoiceField(choices=[(str(i), name) for i, name in enumerate(
        ('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'))])
    period = forms.ChoiceField()
    assignment = forms.ModelChoiceField(queryset=None)

    def __init__(self, *args, periods, year, **kwargs):
        from staff.models import TeacherAssignment
        super().__init__(*args, **kwargs)
        self.fields['period'].choices = [(str(period.pk), str(period)) for period in periods]
        self.fields['assignment'].queryset = TeacherAssignment.objects.filter(
            academic_year=year,
        ).select_related('staff', 'school_class', 'section', 'subject', 'academic_year')
