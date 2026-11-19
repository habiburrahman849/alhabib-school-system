from django import forms
from django.contrib.auth.forms import PasswordChangeForm, UserCreationForm
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password

from .defaults import SYSTEM_DEFAULTS
from .models import UserProfile


class LoginForm(forms.Form):
    username = forms.CharField(max_length=150, widget=forms.TextInput(
        attrs={'autofocus': True, 'autocomplete': 'username'},
    ))
    password = forms.CharField(strip=False, widget=forms.PasswordInput(
        attrs={'autocomplete': 'current-password'},
    ))


class SchoolPasswordChangeForm(PasswordChangeForm):
    def clean_new_password1(self):
        password = self.cleaned_data['new_password1']
        if self.user.check_password(password):
            raise forms.ValidationError('Choose a different password.')
        return password


class SchoolUserForm(UserCreationForm):
    role = forms.ChoiceField(choices=UserProfile.ROLE_CHOICES, initial='Teacher')

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ('username', 'first_name', 'last_name', 'role')


class ResetPasswordForm(forms.Form):
    password = forms.CharField(label='Temporary password', strip=False, widget=forms.PasswordInput(
        attrs={'autocomplete': 'new-password'},
    ))

    def __init__(self, user, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean_password(self):
        password = self.cleaned_data['password']
        validate_password(password, self.user)
        return password


class SettingForm(forms.Form):
    def __init__(self, key, setting, *args, **kwargs):
        super().__init__(*args, **kwargs)
        default, description = SYSTEM_DEFAULTS[key]
        value = setting.setting_value if setting else default
        if key in {'CardFee', 'CertificateFee', 'LateFinePerDay'}:
            field = forms.DecimalField(min_value=0, max_digits=12, decimal_places=2)
        elif key == 'PromotionMinPercentage':
            field = forms.DecimalField(min_value=0, max_value=100, decimal_places=2)
        elif key == 'PeriodMinutes':
            field = forms.IntegerField(min_value=1)
        elif key == 'BlockDocumentsIfDues':
            field = forms.ChoiceField(choices=[('true', 'Yes'), ('false', 'No')])
            value = {'1': 'true', '0': 'false', 'yes': 'true', 'no': 'false'}.get(
                value.lower(), value.lower()
            )
        elif key == 'RegNoPrefix':
            field = forms.RegexField(r'^[A-Za-z][A-Za-z0-9]{0,11}$', max_length=12,
                                     help_text='Use up to 12 letters and digits, starting with a letter.')
        elif key == 'LateAfterTime':
            field = forms.RegexField(r'^(?:[01][0-9]|2[0-3]):[0-5][0-9]$', max_length=5,
                                     help_text='Use 24-hour local time, for example 09:00.')
        elif key == 'ExpectedDailyHours':
            field = forms.DecimalField(min_value=0, max_value=24, max_digits=4, decimal_places=2)
        else:
            field = forms.CharField(max_length=500, required=key == 'SchoolName')
        field.label = setting.description if setting and setting.description else description
        field.initial = value
        self.fields['value'] = field
