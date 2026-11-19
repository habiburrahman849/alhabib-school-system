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
