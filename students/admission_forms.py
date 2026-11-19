from pathlib import Path
from decimal import Decimal
import re
from uuid import uuid4

from PIL import Image
from django import forms
from django.utils import timezone

from academics.models import SchoolClass, Section

from .forms import GuardianChoiceField, GuardianSelect, SectionSelect, date_input
from .models import (
    ADMISSION_DOCUMENT_FIELDS, GUARDIAN_ROLES, OCCUPATIONS, STUDENT_RELATIONS,
    Guardian, Student, StudentEnrollment, choices, configured_card_fee,
)

NAME_PATTERN = r'^[A-Za-z\s.\-]+$'
PHONE_PATTERN = r'^[0-9]{11}$'
CNIC_PATTERN = r'^[0-9]{5}-[0-9]{7}-[0-9]$'
NAME_ERROR = 'Use letters, spaces, dots, or hyphens only.'
PHONE_ERROR = 'Enter exactly 11 digits.'
CNIC_ERROR = 'Enter a CNIC in the format 12345-1234567-1.'
ZERO = Decimal('0.00')
FEE_FIELDS = ('admission_fee', 'tuition_fee', 'card_fee', 'exam_fee', 'concession_amount')


def checked_text(pattern, message, *, label=None, required=True, max_length=150):
    return forms.RegexField(pattern, label=label, required=required, max_length=max_length,
                            error_messages={'invalid': message}, widget=forms.TextInput(
                                attrs={'data-pattern': pattern, 'data-pattern-error': message},
                            ))


def formatted_cnic(value):
    if re.fullmatch(r'[0-9]{13}', value):
        return f'{value[:5]}-{value[5:12]}-{value[-1]}'
    return value


class WizardForm(forms.Form):
    def __init__(self, *args, partial=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.partial = partial
        if partial:
            for field in self.fields.values():
                field.required = False


class BasicAdmissionForm(WizardForm):
    registration_no = forms.CharField(label='Registration no.', required=False, disabled=True,
                                      widget=forms.TextInput(attrs={'readonly': True}),
                                      help_text='The number is assigned when you save this step.')
    first_name = checked_text(NAME_PATTERN, NAME_ERROR, max_length=80)
    last_name = checked_text(NAME_PATTERN, NAME_ERROR, required=False, max_length=80)
    gender = forms.ChoiceField(choices=[('', 'Select gender'), *Student.Gender.choices])
    date_of_birth = forms.DateField(widget=date_input())
    admission_date = forms.DateField(widget=date_input(), initial=timezone.localdate)
    admission_class = forms.ModelChoiceField(queryset=SchoolClass.objects.filter(is_active=True), label='Admission class')
    section = forms.ModelChoiceField(
        queryset=Section.objects.filter(is_active=True, school_class__is_active=True).select_related('school_class'),
        widget=SectionSelect,
    )
    roll_no = forms.IntegerField(label='Roll no.', min_value=1, max_value=2147483647, required=False,
                                 help_text='Leave blank to assign the next available roll number.')
    gr_no = forms.CharField(label='GR no.', max_length=40, required=False)

    def __init__(self, *args, year, **kwargs):
        super().__init__(*args, **kwargs)
        self.year = year
        self.fields['admission_class'].widget.attrs['data-placement-class'] = ''

    def clean(self):
        info = super().clean()
        born, admitted = info.get('date_of_birth'), info.get('admission_date')
        if born and (born > timezone.localdate() or (admitted and born > admitted)):
            self.add_error('date_of_birth', 'Date of birth must be on or before today and the admission date.')
        if not self.year and not self.partial:
            self.add_error(None, 'Set a current academic year in Academics before continuing.')
        school_class, section, roll = (info.get(key) for key in ('admission_class', 'section', 'roll_no'))
        if school_class and section and section.school_class_id != school_class.pk:
            self.add_error('section', 'Choose a section that belongs to the admission class.')
        elif self.year and school_class and section and roll is not None and StudentEnrollment.objects.filter(
            academic_year=self.year, school_class=school_class, section=section, roll_no=roll,
        ).exists():
            self.add_error('roll_no', 'That roll number is already assigned in this section and year.')
        return info


GUARDIAN_FIELDS = ('full_name', 'relation', 'relation_other', 'student_relation', 'student_relation_other',
                   'cnic', 'occupation', 'occupation_other', 'phone', 'phone2', 'whatsapp')
CONTACT_FIELDS = ('father_name', 'is_orphan')
OTHER_FIELDS = ('tehsil', 'village', 'city', 'district', 'home_address', 'permanent_address', 'is_hafiz_ul_quran',
                'hobbies_skills', 'sports', 'previous_school', 'character_certificate_received', 'remarks')
YES_NO = [('', 'Select Yes or No'), ('yes', 'Yes'), ('no', 'No')]


def other_choices(form, info, fields, require=True):
    for field in fields:
        custom = f'{field}_other'
        if info.get(field) != 'Other':
            info[custom] = ''
        elif require and not info.get(custom) and custom not in form.errors:
            form.add_error(custom, 'Enter details for Other.')


class ContactAdmissionForm(WizardForm):
    guardian_mode = forms.ChoiceField(label='Guardian source', initial='new',
                                      choices=[('new', 'Create a guardian'), ('existing', 'Use an existing guardian')])
    existing_guardian = GuardianChoiceField(queryset=Guardian.objects.all(), required=False,
                                            widget=GuardianSelect(attrs={'data-guardian-select': ''}))
    guardian_is_father = forms.BooleanField(label='Guardian is Father', required=False)
    father_name = checked_text(NAME_PATTERN, NAME_ERROR, label='Father / parent name', required=False)
    guardian_full_name = checked_text(NAME_PATTERN, NAME_ERROR, label='Guardian full name', required=False)
    is_orphan = forms.ChoiceField(label='Is the student an Orphan?', choices=YES_NO)
    guardian_relation = forms.ChoiceField(label='Who is the Guardian?', choices=[('', 'Select a guardian role'), *choices(GUARDIAN_ROLES)], required=False)
    guardian_relation_other = forms.CharField(label='Other guardian role', max_length=50, required=False)
    guardian_student_relation = forms.ChoiceField(label='Relation with Student', choices=[('', 'Select a relationship'), *choices(STUDENT_RELATIONS)], required=False)
    guardian_student_relation_other = forms.CharField(label='Other relation with student', max_length=50, required=False)
    guardian_cnic = checked_text(CNIC_PATTERN, CNIC_ERROR, label='Guardian CNIC', required=False, max_length=15)
    guardian_occupation = forms.ChoiceField(label='Occupation', choices=[('', 'Select an occupation'), *choices(OCCUPATIONS)], required=False)
    guardian_occupation_other = forms.CharField(label='Other occupation', max_length=100, required=False)
    guardian_phone = checked_text(PHONE_PATTERN, PHONE_ERROR, label='Phone', required=False, max_length=11)
    guardian_phone2 = checked_text(PHONE_PATTERN, PHONE_ERROR, label='Phone 2', required=False, max_length=11)
    guardian_whatsapp = checked_text(PHONE_PATTERN, PHONE_ERROR, label='WhatsApp', required=False, max_length=11)

    def clean(self):
        info = super().clean()
        source = info.get('guardian_mode')
        if source == 'existing':
            guardian = info.get('existing_guardian')
            if guardian:
                info.update({f'guardian_{field}': getattr(guardian, field) for field in GUARDIAN_FIELDS})
                info['guardian_cnic'] = formatted_cnic(guardian.cnic)
                checks = [('guardian_full_name', NAME_PATTERN), ('guardian_cnic', CNIC_PATTERN), ('guardian_phone', PHONE_PATTERN)]
                checks += [(f'guardian_{name}', PHONE_PATTERN) for name in ('phone2', 'whatsapp') if getattr(guardian, name)]
                if not self.partial and any(not re.fullmatch(pattern, info[field]) for field, pattern in checks):
                    self.add_error('existing_guardian', 'Update this guardian’s name, CNIC, or phone details in Guardians & Visits before continuing.')
                if guardian.relation.casefold() == 'father':
                    info['father_name'] = guardian.full_name
                if not self.partial and (
                    guardian.relation not in GUARDIAN_ROLES or guardian.student_relation not in STUDENT_RELATIONS
                    or any(info.get(f'guardian_{field}') == 'Other' and not info.get(f'guardian_{field}_other')
                           for field in ('relation', 'student_relation', 'occupation'))
                ):
                    self.add_error('existing_guardian', 'Complete this guardian’s relationship and Other details in Guardians & Visits.')
            elif not self.partial and 'existing_guardian' not in self.errors:
                self.add_error('existing_guardian', 'Choose a guardian.')
        elif source == 'new':
            if info.get('guardian_is_father'):
                info['guardian_relation'] = 'Father'
            if info.get('guardian_relation', '').casefold() == 'father':
                name = info.get('father_name') or info.get('guardian_full_name', '')
                info['father_name'] = info['guardian_full_name'] = name
            if not self.partial:
                for field in ('guardian_full_name', 'guardian_relation', 'guardian_student_relation', 'guardian_cnic', 'guardian_phone'):
                    if not info.get(field) and field not in self.errors:
                        self.add_error(field, 'This field is required.')
            other_choices(self, info, ('guardian_relation', 'guardian_student_relation', 'guardian_occupation'), not self.partial)
        if not self.partial and not info.get('father_name') and 'father_name' not in self.errors:
            self.add_error('father_name', 'Enter the father or parent name.')
        return info


class OtherAdmissionForm(WizardForm):
    tehsil = forms.CharField(max_length=100, required=False)
    village = forms.CharField(max_length=100, required=False)
    city = forms.CharField(max_length=100, required=False)
    district = forms.CharField(max_length=100, required=False)
    home_address = forms.CharField(label='Present Address', max_length=4000, widget=forms.Textarea(attrs={'rows': 2}))
    permanent_address = forms.CharField(label='Permanent Address', max_length=4000, required=False,
                                        widget=forms.Textarea(attrs={'rows': 2}))
    same_as_present = forms.BooleanField(label='Same as Present Address', required=False)
    is_hafiz_ul_quran = forms.ChoiceField(label='Is the student Hafiz-ul-Quran?', choices=YES_NO)
    hobbies_skills = forms.CharField(label='Hobbies / Skills', max_length=255, required=False)
    sports = forms.CharField(label='Sports names', max_length=255, required=False,
                            widget=forms.TextInput(attrs={'placeholder': 'e.g. Cricket, Football, Swimming'}))
    from_another_school = forms.ChoiceField(
        label='Did this student come from another school?',
        choices=[('', 'Select Yes or No'), ('yes', 'Yes'), ('no', 'No')],
        required=False,
    )
    previous_school = forms.CharField(max_length=150, required=False)
    character_certificate_received = forms.BooleanField(required=False)
    remarks = forms.CharField(required=False, max_length=5000, widget=forms.Textarea(attrs={'rows': 3}))
    sibling_check = forms.ChoiceField(label='Does this student have a sibling already in school?',
                                     choices=[('yes', 'Yes'), ('no', 'No'), ('later', 'Add Later')], initial='later')
    siblings = forms.ModelMultipleChoiceField(queryset=Student.objects.exclude(status=Student.Status.DRAFT),
                                              required=False, widget=forms.SelectMultiple(attrs={'size': 6}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.is_bound and self.data.get('from_another_school') == 'no':
            self.fields['previous_school'].disabled = True
            self.fields['character_certificate_received'].disabled = True

    def clean(self):
        info = super().clean()
        if info.get('same_as_present'):
            info['permanent_address'] = info.get('home_address', '')
        if info.get('from_another_school') == 'no':
            info['previous_school'] = ''
            info['character_certificate_received'] = False
        if info.get('sibling_check') == 'yes' and not info.get('siblings') and not self.partial:
            self.add_error('siblings', 'Select one or more siblings, or choose Add Later.')
        return info


def money(label, required=True):
    return forms.DecimalField(label=label, max_digits=12, decimal_places=2, min_value=ZERO, required=required,
                              initial=ZERO, widget=forms.NumberInput(attrs={'step': '0.01', 'min': '0'}))


class FeeAdmissionForm(WizardForm):
    admission_fee = money('Admission fee')
    tuition_fee = money('Tuition fee')
    card_fee = money('Card fee')
    exam_fee = money('Exam fee')
    concession_amount = money('Concession amount', required=False)
    concession_reason = forms.CharField(max_length=255, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['card_fee'].initial = configured_card_fee()

    def clean(self):
        info = super().clean()
        if not self.partial and all(key in info for key in FEE_FIELDS):
            if (info['concession_amount'] or ZERO) > sum((info[key] for key in FEE_FIELDS[:-1]), ZERO):
                self.add_error('concession_amount', 'Concession cannot exceed the combined fees.')
        return info


UPLOAD_FIELDS = ('photo', 'character_certificate_file', *ADMISSION_DOCUMENT_FIELDS)
SCAN_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.pdf'}
IMAGE_EXTENSIONS = {'.jpg': 'JPEG', '.jpeg': 'JPEG', '.png': 'PNG', '.webp': 'WEBP'}


class DocumentAdmissionForm(WizardForm):
    photo = forms.ImageField(label='Student Picture', required=False,
                             widget=forms.FileInput(attrs={'accept': '.jpg,.jpeg,.png'}))
    character_certificate_file = forms.FileField(label='Character certificate', required=False)
    school_leaving_certificate_file = forms.FileField(label='School Leaving Certificate', required=False)
    form_b_file = forms.FileField(label='Student Form-B', required=False)
    parent_cnic_front = forms.FileField(label='Parent / Guardian CNIC Front', required=False)
    parent_cnic_back = forms.FileField(label='Parent / Guardian CNIC Back', required=False)
    domicile_file = forms.FileField(label='Domicile', required=False)
    other_document_file = forms.FileField(label='Other document', required=False)

    def __init__(self, *args, transfer=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.transfer = transfer
        self.upload_names = {}
        self.fields['photo'].help_text = 'Passport Size (35mm × 45mm)'
        for name in self.fields.keys() - {'photo'}:
            self.fields[name].widget = forms.FileInput(attrs={'accept': '.jpg,.jpeg,.png,.pdf'})
            self.fields[name].help_text = 'JPG, JPEG, PNG, or PDF up to 5 MB.'

    def clean(self):
        info = super().clean()
        for field in UPLOAD_FIELDS:
            if uploaded := self.files.get(field):
                self.validate_upload(field, uploaded)
        if not self.partial:
            transfer_files = ('character_certificate_file', 'school_leaving_certificate_file') if self.transfer else ()
            for field in ('parent_cnic_front', 'parent_cnic_back', 'photo', *transfer_files):
                if not info.get(field) and field not in self.errors:
                    self.add_error(field, 'Upload this document before continuing.')
        return info

    def validate_upload(self, field, file):
        if file.size > 5 * 1024 * 1024:
            self.add_error(field, 'This file exceeds the 5 MB limit.')
            return
        extension = Path(file.name).suffix.lower()
        allowed = SCAN_EXTENSIONS - {'.pdf'} if field == 'photo' else SCAN_EXTENSIONS
        valid = False
        if extension in allowed:
            try:
                file.seek(0)
                if extension == '.pdf':
                    valid = file.read(5) == b'%PDF-'
                else:
                    with Image.open(file) as image:
                        valid = image.format == IMAGE_EXTENSIONS[extension]
                        image.verify()
            except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
                valid = False
            finally:
                file.seek(0)
        if not valid:
            self.add_error(field, 'Choose a valid image.' if field == 'photo' else 'Choose a valid JPG, JPEG, PNG, or PDF.')
        else:
            self.upload_names[field] = file.name
            file.name = f'{uuid4().hex}{extension}'


