from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from django.db.models import Q
from django.utils import timezone

from academics.models import AcademicYear
from students.forms import SectionSelect

from .models import Staff, TeacherAssignment
from .selectors import active_teachers, available_teacher_accounts, section_records


def date_input():
    return forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'})


class LeaveForm(forms.Form):
    leave_date = forms.DateField(initial=timezone.localdate, widget=date_input())


class StaffFilter(forms.Form):
    q = forms.CharField(label='Search', required=False, max_length=150, widget=forms.TextInput(attrs={'type': 'search'}))
    staff_type = forms.ChoiceField(choices=[('', 'All staff types'), *Staff.Type.choices], required=False)
    state = forms.ChoiceField(choices=[('', 'All staff'), *Staff.Status.choices], required=False)


class AccountLinkForm(forms.Form):
    account = forms.ModelChoiceField(queryset=available_teacher_accounts(), label='Existing teacher account')


class TeacherAccountForm(UserCreationForm):
    class Meta(UserCreationForm.Meta):
        model = User
        fields = ('username', 'first_name', 'last_name')


class AssignmentForm(forms.ModelForm):
    class Meta:
        model = TeacherAssignment
        fields = ('academic_year', 'staff', 'school_class', 'section', 'subject')
        widgets = {'section': SectionSelect}
        labels = {'staff': 'Teacher', 'school_class': 'Class'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['academic_year'].initial = AcademicYear.objects.filter(is_current=True).first()
        self.fields['staff'].queryset = Staff.objects.filter(
            Q(pk__in=active_teachers().values('pk')) | Q(pk=self.instance.staff_id),
        )
        self.fields['section'].queryset = section_records()


class SectionHeadForm(forms.Form):
    teacher = forms.ModelChoiceField(queryset=active_teachers(), label='Head teacher', required=False)
