from django import forms

from staff.forms import date_input
from staff.selectors import staff_records

from .models import Holiday, StaffAttendance


class AttendanceFilter(forms.Form):
    date = forms.DateField(required=False, widget=date_input())
    staff = forms.ModelChoiceField(queryset=staff_records(), required=False, empty_label='All staff')


class AttendanceCorrectionForm(forms.Form):
    check_in = forms.DateTimeField(required=False, widget=forms.DateTimeInput(
        format='%Y-%m-%dT%H:%M:%S', attrs={'type': 'datetime-local', 'step': '1'},
    ))
    check_out = forms.DateTimeField(required=False, widget=forms.DateTimeInput(
        format='%Y-%m-%dT%H:%M:%S', attrs={'type': 'datetime-local', 'step': '1'},
    ))
    status = forms.ChoiceField(choices=StaffAttendance.Status.choices)
    reason = forms.CharField(max_length=500, widget=forms.Textarea(attrs={'rows': 3}))


class HolidayForm(forms.ModelForm):
    class Meta:
        model = Holiday
        fields = ('holiday_date', 'title')
        widgets = {'holiday_date': date_input()}
