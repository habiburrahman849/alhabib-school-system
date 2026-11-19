from pathlib import Path

from PIL import Image
from django import forms
from django.contrib.auth.forms import UsernameField
from django.contrib.auth.validators import UnicodeUsernameValidator
from django.utils import timezone

from students.admission_forms import WizardForm, YES_NO, checked_text

from .forms import date_input
from .models import Staff


NAME = r'^[A-Za-z]+(?: +[A-Za-z]+)*$'
NAME_ERROR = 'Enter letters and spaces only.'
DOCUMENTS = {
    'photo': ('Passport-Size Picture', 'Mandatory'),
    'cnic_front': ('CNIC Front', 'Mandatory'),
    'cnic_back': ('CNIC Back', 'Mandatory'),
    'cv_file': ('CV / Resume', 'Mandatory'),
    'certificates_file': ('Degree / Experience Certificates', 'Optional'),
}
IMAGE_TYPES = {'.jpg': 'JPEG', '.jpeg': 'JPEG', '.png': 'PNG'}


class BasicForm(WizardForm):
    staff_code = forms.CharField(label='Staff code', disabled=True, required=False,
                                 widget=forms.TextInput(attrs={'readonly': True}))
    staff_type = forms.ChoiceField(choices=[('', 'Select staff type'), *Staff.Type.choices])
    full_name = checked_text(NAME, NAME_ERROR, max_length=150)
    father_name = checked_text(NAME, NAME_ERROR, max_length=120, label='Father name')
    gender = forms.ChoiceField(choices=[('', 'Select gender'), *Staff.Gender.choices])
    date_of_birth = forms.DateField(widget=date_input())
    cnic = checked_text(r'^[0-9]{5}-[0-9]{7}-[0-9]$', 'Use the CNIC format 12345-1234567-1.',
                        label='CNIC', max_length=15)
    phone = checked_text(r'^03[0-9]{9}$', 'Enter 11 digits beginning with 03.', max_length=11)
    email = forms.EmailField(required=False)
    address = forms.CharField(max_length=4000, widget=forms.Textarea(attrs={'rows': 2}))
    join_date = forms.DateField(widget=date_input())

    def clean(self):
        info = super().clean()
        born, joined = info.get('date_of_birth'), info.get('join_date')
        if born and (born > timezone.localdate() or (joined and born > joined)):
            self.add_error('date_of_birth', 'Enter a date on or before today and the join date.')
        return info


class EducationForm(WizardForm):
    qualification = forms.CharField(label='Highest qualification', max_length=150)
    specialization = forms.CharField(max_length=120, help_text='For example, Mathematics, Montessori, or Admin.')
    degree_title = forms.CharField(max_length=120, required=False)
    university_board = forms.CharField(label='University / board', max_length=150, required=False)
    passing_year = forms.IntegerField(min_value=1, max_value=9999, required=False)
    professional_qualification = forms.CharField(max_length=100, required=False)


class ExperienceForm(WizardForm):
    has_experience = forms.ChoiceField(label='Does this staff member have prior experience?', choices=YES_NO)
    previous_institution = forms.CharField(max_length=150, required=False)
    experience_years = forms.DecimalField(max_digits=4, decimal_places=1, min_value=0, required=False)
    previous_designation = forms.CharField(max_length=100, required=False)
    experience_remarks = forms.CharField(max_length=4000, required=False, widget=forms.Textarea(attrs={'rows': 2}))
    details = ('previous_institution', 'experience_years', 'previous_designation', 'experience_remarks')

    def clean(self):
        info = super().clean()
        if info.get('has_experience') == 'yes':
            if not self.partial:
                for name in self.details[:2]:
                    if info.get(name) in (None, '') and name not in self.errors:
                        self.add_error(name, 'This field is required for prior experience.')
        else:
            for name in self.details:
                self.errors.pop(name, None)
                info[name] = None if name == 'experience_years' else ''
        return info


class SalaryForm(WizardForm):
    basic_salary = forms.DecimalField(max_digits=12, decimal_places=2, min_value=0)
    allowances = forms.DecimalField(max_digits=12, decimal_places=2, min_value=0, required=False)
    bank_name = forms.CharField(max_length=100, required=False)
    bank_account_no = forms.CharField(label='Bank account no.', max_length=60, required=False)
    create_login = forms.ChoiceField(label='Create Portal Login Account?', choices=YES_NO[1:], initial='no', required=False)
    username = UsernameField(max_length=150, validators=[UnicodeUsernameValidator()], required=False)

    def __init__(self, *args, login_available=True, existing=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not login_available:
            del self.fields['create_login'], self.fields['username']
        if existing:
            self.fields['rating'] = forms.DecimalField(min_value=0, max_digits=4, decimal_places=2, required=False)

    def clean(self):
        info = super().clean()
        if info.get('create_login') == 'yes':
            if not self.partial and not info.get('username') and 'username' not in self.errors:
                self.add_error('username', 'Enter a username for the portal account.')
        else:
            self.errors.pop('username', None)
            info['username'] = ''
        return info


class AttachmentsForm(WizardForm):
    remarks = forms.CharField(max_length=4000, required=False, widget=forms.Textarea(attrs={'rows': 2}))

    def __init__(self, *args, documents, **kwargs):
        super().__init__(*args, **kwargs)
        self.documents = documents
        for name, (label, status) in DOCUMENTS.items():
            accept = '.jpg,.jpeg,.png' if name == 'photo' else '.jpg,.jpeg,.png,.pdf'
            self.fields[name] = forms.FileField(label=label, required=False,
                                                widget=forms.FileInput(attrs={
                                                    'accept': accept,
                                                    'aria-required': 'true' if status == 'Mandatory' and not documents.get(name) else 'false',
                                                }))

    def clean(self):
        info = super().clean()
        for name, (_, status) in DOCUMENTS.items():
            if file := info.get(name):
                self.validate_upload(name, file)
            elif not self.partial and status == 'Mandatory' and not self.documents.get(name) and name not in self.errors:
                self.add_error(name, 'Upload this document before continuing.')
        return info

    def validate_upload(self, name, file):
        if file.size > 5 * 1024 * 1024:
            self.add_error(name, 'This file exceeds the 5 MB limit.')
            return
        extension = Path(file.name).suffix.lower()
        valid = False
        try:
            if extension == '.pdf' and name != 'photo':
                valid = file.read(5) == b'%PDF-'
            elif extension in IMAGE_TYPES:
                with Image.open(file) as image:
                    valid = image.format == IMAGE_TYPES[extension]
                    image.verify()
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            pass
        finally:
            file.seek(0)
        if not valid:
            self.add_error(name, 'Choose a valid JPG or PNG image.' if name == 'photo' else
                           'Choose a valid JPG, PNG, or PDF file.')
