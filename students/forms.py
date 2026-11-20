from uuid import uuid4

from PIL import Image, UnidentifiedImageError
from django import forms
from django.contrib.auth.models import User
from django.db.models import Q
from django.utils import timezone
from django.core.validators import RegexValidator

from academics.models import AcademicYear, SchoolClass, Section

from .models import (
    ADMISSION_DOCUMENT_FIELDS, Guardian, GuardianInteraction, SectionStaffAssignment,
    Student, StudentEnrollment, StudentExit, StudentSibling, normalize_identity,
)
from .services import next_roll


def date_input():
    return forms.DateInput(format='%Y-%m-%d', attrs={'type': 'date'})


class GuardianForm(forms.ModelForm):
    class Meta:
        model = Guardian
        fields = ('full_name', 'cnic', 'relation', 'relation_other', 'student_relation', 'student_relation_other',
                  'occupation', 'occupation_other', 'phone', 'phone2', 'whatsapp', 'address')
        widgets = {'address': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, strict_contact=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.strict_contact = strict_contact
        if strict_contact:
            from .admission_forms import NAME_ERROR, NAME_PATTERN, PHONE_ERROR, PHONE_PATTERN, formatted_cnic

            self.fields['student_relation'].required = True
            self.fields['full_name'].validators.append(RegexValidator(NAME_PATTERN, NAME_ERROR))
            self.initial['cnic'] = formatted_cnic(self.instance.cnic)
            for field in ('phone', 'phone2', 'whatsapp'):
                self.fields[field].validators.append(RegexValidator(PHONE_PATTERN, PHONE_ERROR))

    def clean_cnic(self):
        supplied = self.cleaned_data['cnic']
        if self.strict_contact:
            from .admission_forms import CNIC_ERROR, CNIC_PATTERN

            RegexValidator(CNIC_PATTERN, CNIC_ERROR)(supplied)
        value = normalize_identity(supplied)
        if not value:
            raise forms.ValidationError('Enter the guardian’s CNIC.')
        return value

    def clean(self):
        from .admission_forms import other_choices

        cleaned = super().clean()
        other_choices(self, cleaned, ('relation', 'student_relation', 'occupation'))
        return cleaned


class GuardianChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, guardian):
        return f'{guardian.full_name} · {guardian.cnic} · {guardian.phone}'


class GuardianSelect(forms.Select):
    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        if hasattr(value, 'instance') and value.instance.relation.casefold() == 'father':
            option['attrs']['data-father-name'] = value.instance.full_name
        return option


class StudentForm(forms.ModelForm):
    class Meta:
        model = Student
        fields = ('registration_no', 'gr_no', 'first_name', 'last_name', 'gender', 'date_of_birth', 'form_b', 'photo',
                  'admission_date', 'admission_class', 'father_name', 'home_address', 'village', 'district',
                  'previous_school', 'character_certificate_received', 'character_certificate_file', 'status')
        widgets = {
            'date_of_birth': date_input(),
            'admission_date': date_input(),
            'home_address': forms.Textarea(attrs={'rows': 3}),
            'photo': forms.FileInput(attrs={'accept': 'image/jpeg,image/png,image/webp'}),
            'character_certificate_file': forms.FileInput(attrs={'accept': 'application/pdf,image/jpeg,image/png,image/webp'}),
        }
        help_texts = {'registration_no': 'Leave blank to generate a registration number.',
                      'photo': 'JPEG, PNG, or WebP up to 5 MB.',
                      'character_certificate_file': 'PDF, JPEG, PNG, or WebP up to 10 MB.'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['admission_date'].initial = timezone.localdate
        original = self.instance.admission_class_id
        self.fields['admission_class'].queryset = SchoolClass.objects.filter(Q(is_active=True) | Q(pk=original))

    def clean_registration_no(self):
        value = self.cleaned_data['registration_no'].strip() or self.instance.registration_no
        if value and Student.objects.filter(registration_no__iexact=value).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('That registration number is already in use.')
        return value

    def clean_form_b(self):
        return normalize_identity(self.cleaned_data['form_b'])

    def clean_photo(self):
        photo = self.cleaned_data['photo']
        if photo and hasattr(photo, 'image'):
            extensions = {'JPEG': 'jpg', 'PNG': 'png', 'WEBP': 'webp'}
            if photo.size > 5 * 1024 * 1024 or photo.image.format not in extensions:
                raise forms.ValidationError('Upload a JPEG, PNG, or WebP image up to 5 MB.')
            photo.name = f'{uuid4().hex}.{extensions[photo.image.format]}'
        return photo

    def clean_character_certificate_file(self):
        certificate = self.files.get(self.add_prefix('character_certificate_file'))
        if not certificate:
            return self.cleaned_data['character_certificate_file']
        if certificate.size > 10 * 1024 * 1024:
            raise forms.ValidationError('Upload a certificate up to 10 MB.')
        if certificate.read(5) == b'%PDF-':
            extension = 'pdf'
        else:
            certificate.seek(0)
            extensions = {'JPEG': 'jpg', 'PNG': 'png', 'WEBP': 'webp'}
            try:
                with Image.open(certificate) as image:
                    extension = extensions.get(image.format)
                    image.verify()
            except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
                extension = None
            if extension is None:
                raise forms.ValidationError('Upload a PDF, JPEG, PNG, or WebP certificate.')
        certificate.seek(0)
        certificate.name = f'{uuid4().hex}.{extension}'
        return certificate

    def clean(self):
        cleaned = super().clean()
        born, admitted = cleaned.get('date_of_birth'), cleaned.get('admission_date')
        if born and born > timezone.localdate():
            self.add_error('date_of_birth', 'Date of birth cannot be in the future.')
        elif born and admitted and born > admitted:
            self.add_error('date_of_birth', 'Date of birth must be on or before the admission date.')
        if cleaned.get('character_certificate_file'):
            cleaned['character_certificate_received'] = True
        return cleaned


class StudentEditForm(StudentForm):
    guardian = GuardianChoiceField(
        queryset=Guardian.objects.all(), widget=forms.Select(attrs={'data-guardian-select': ''}),
    )
    is_orphan = forms.ChoiceField(label='Is the student an Orphan?', choices=[('', 'Select Yes or No'), ('yes', 'Yes'), ('no', 'No')])
    is_hafiz_ul_quran = forms.ChoiceField(label='Is the student Hafiz-ul-Quran?', choices=[('', 'Select Yes or No'), ('yes', 'Yes'), ('no', 'No')])
    same_as_present = forms.BooleanField(label='Same as Present Address', required=False)
    from_another_school = forms.ChoiceField(label='Did this student come from another school?',
                                            choices=[('', 'Select Yes or No'), ('yes', 'Yes'), ('no', 'No')],
                                            required=False)

    class Meta(StudentForm.Meta):
        fields = (*StudentForm.Meta.fields, 'guardian', 'is_orphan', 'is_hafiz_ul_quran',
                  'tehsil', 'city', 'permanent_address', 'hobbies_skills', 'sports', 'remarks',
                  *ADMISSION_DOCUMENT_FIELDS)
        widgets = {**StudentForm.Meta.widgets, 'remarks': forms.Textarea(attrs={'rows': 3}),
                   'permanent_address': forms.Textarea(attrs={'rows': 2}),
                   'sports': forms.TextInput(attrs={'placeholder': 'e.g. Cricket, Football, Swimming'}),
                   **{name: forms.FileInput(attrs={'accept': '.jpg,.jpeg,.png,.pdf'})
                      for name in ADMISSION_DOCUMENT_FIELDS}}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .admission_forms import NAME_ERROR, NAME_PATTERN

        self.fields['status'].choices = [item for item in Student.Status.choices if item[0] != Student.Status.DRAFT]
        self.fields['home_address'].label = 'Present Address'
        self.fields['photo'].help_text = 'Passport Size (35mm × 45mm) · JPG or PNG up to 5 MB.'
        self.fields['character_certificate_file'].help_text = 'JPG, PNG, or PDF up to 5 MB.'
        self.initial['is_orphan'] = 'yes' if self.instance.is_orphan else 'no'
        self.initial['is_hafiz_ul_quran'] = 'yes' if self.instance.is_hafiz_ul_quran else 'no'
        self.fields['sports'].label = 'Sports names'
        self.initial['from_another_school'] = (
            'yes' if self.instance.previous_school or self.instance.school_leaving_certificate_file else ''
        )
        for name in ('first_name', 'last_name', 'father_name'):
            self.fields[name].validators.append(RegexValidator(NAME_PATTERN, NAME_ERROR))

    def clean_is_orphan(self):
        return self.cleaned_data['is_orphan'] == 'yes'

    def clean_is_hafiz_ul_quran(self):
        return self.cleaned_data['is_hafiz_ul_quran'] == 'yes'

    def clean_photo(self):
        return self.cleaned_data['photo']

    def clean_character_certificate_file(self):
        return self.cleaned_data['character_certificate_file']

    def clean(self):
        from .admission_forms import DocumentAdmissionForm, UPLOAD_FIELDS

        cleaned = super().clean()
        if cleaned.get('same_as_present'):
            cleaned['permanent_address'] = cleaned.get('home_address', '')
        if cleaned.get('from_another_school') == 'no':
            cleaned['previous_school'] = ''
            cleaned['character_certificate_received'] = False
        uploads = {name: self.files[name] for name in UPLOAD_FIELDS if name in self.files and name not in self.errors}
        if uploads:
            documents = DocumentAdmissionForm({}, files=uploads, partial=True)
            for name, errors in documents.errors.items():
                self.add_error(name, errors)
        if cleaned.get('from_another_school') == 'yes' and (
            self.initial['from_another_school'] != 'yes' or cleaned.get('previous_school') != self.initial.get('previous_school')
        ):
            for name in ('character_certificate_file', 'school_leaving_certificate_file'):
                if not cleaned.get(name) and name not in self.errors:
                    self.add_error(name, 'Upload this certificate for the transfer.')
        return cleaned


class SectionSelect(forms.Select):
    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(name, value, label, selected, index, subindex, attrs)
        if hasattr(value, 'instance'):
            option['attrs']['data-class'] = value.instance.school_class_id
        return option


class PlacementFilters(forms.Form):
    year = forms.ModelChoiceField(queryset=AcademicYear.objects.order_by('-start_date', '-pk'), required=False,
                                  empty_label='All academic years')
    school_class = forms.ModelChoiceField(label='Class', queryset=SchoolClass.objects.all(), required=False,
                                          empty_label='All classes')
    section = forms.ModelChoiceField(queryset=Section.objects.select_related('school_class').order_by(
        'school_class__display_order', 'section_name', 'pk',
    ), widget=SectionSelect, required=False, empty_label='All sections')
    q = forms.CharField(label='Search', max_length=150, required=False, widget=forms.TextInput(
        attrs={'type': 'search', 'placeholder': 'Name, registration, or contact'},
    ))


class DirectoryFilters(PlacementFilters):
    status = forms.ChoiceField(choices=[('', 'All statuses'), *Student.Status.choices], required=False)


class EnrollmentForm(forms.ModelForm):
    placeholder = 'Leave blank to assign automatically'
    roll_no = forms.IntegerField(label='Roll no.', min_value=1, max_value=2147483647, required=False,
                                 widget=forms.NumberInput(attrs={'placeholder': placeholder}),
                                 help_text='Leave blank to use the next available roll number.')

    class Meta:
        model = StudentEnrollment
        fields = ('academic_year', 'school_class', 'section', 'roll_no', 'result')
        widgets = {'section': SectionSelect}
        labels = {'school_class': 'Class'}

    def __init__(self, *args, year=None, student=None, **kwargs):
        super().__init__(*args, **kwargs)
        if student is not None:
            self.instance.student = student
        self.fields['academic_year'].queryset = AcademicYear.objects.order_by('-start_date', '-pk')
        self.fields['academic_year'].initial = year
        self.fields['school_class'].queryset = SchoolClass.objects.filter(
            Q(is_active=True) | Q(pk=self.instance.school_class_id)
        )
        self.fields['section'].queryset = Section.objects.filter(
            Q(is_active=True, school_class__is_active=True) | Q(pk=self.instance.section_id)
        ).select_related('school_class').order_by('school_class__display_order', 'section_name', 'pk')

    def clean(self):
        cleaned = super().clean()
        year, school_class, section = (cleaned.get(field) for field in ('academic_year', 'school_class', 'section'))
        if not all((year, school_class, section)):
            return cleaned
        if section.school_class_id != school_class.pk:
            self.add_error('section', 'Select a section that belongs to the chosen class.')
            return cleaned
        existing = StudentEnrollment.objects.exclude(pk=self.instance.pk)
        if self.instance.student_id and existing.filter(student_id=self.instance.student_id, academic_year=year).exists():
            self.add_error('academic_year', 'This student already has an enrollment for that academic year.')
        roll = cleaned.get('roll_no')
        if roll is None and 'roll_no' not in self.errors:
            cleaned['roll_no'] = next_roll(year, school_class, section, exclude_pk=self.instance.pk)
        elif roll is not None and existing.filter(academic_year=year, school_class=school_class,
                                                  section=section, roll_no=roll).exists():
            self.add_error('roll_no', 'That roll number is already assigned in this section and year.')
        return cleaned


class EnrollmentStudentForm(forms.Form):
    student = forms.ModelChoiceField(queryset=Student.objects.exclude(status=Student.Status.DRAFT))


class SiblingForm(forms.Form):
    sibling_student = forms.ModelChoiceField(label='Step-sibling or cousin', queryset=Student.objects.none())

    def __init__(self, student, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['sibling_student'].queryset = Student.objects.exclude(
            Q(guardian_id=student.guardian_id) | Q(status=Student.Status.DRAFT)
        )


class StudentSiblingEditForm(forms.Form):
    siblings = forms.ModelMultipleChoiceField(label='Manually linked siblings', queryset=Student.objects.none(), required=False)

    def __init__(self, student, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['siblings'].queryset = Student.objects.exclude(Q(pk=student.pk) | Q(status=Student.Status.DRAFT))
        links = StudentSibling.objects.filter(Q(student=student) | Q(sibling_student=student))
        self.initial['siblings'] = [link.sibling_student_id if link.student_id == student.pk else link.student_id
                                    for link in links]


class GuardianInteractionForm(forms.ModelForm):
    class Meta:
        model = GuardianInteraction
        fields = ('student', 'interaction_type', 'interaction_date', 'details', 'status')
        widgets = {'interaction_date': date_input(), 'details': forms.Textarea(attrs={'rows': 5})}

    def __init__(self, guardian, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['student'].queryset = Student.objects.filter(
            Q(guardian=guardian) | Q(pk=self.instance.student_id)
        )
        self.fields['interaction_date'].initial = timezone.localdate


class StudentExitForm(forms.ModelForm):
    class Meta:
        model = StudentExit
        fields = ('exit_date', 'exit_type', 'reason', 'new_school', 'transfer_cert_log')
        widgets = {'exit_date': date_input(), 'reason': forms.Textarea(attrs={'rows': 3})}
        labels = {'transfer_cert_log': 'Existing Transfer Certificate'}

    def __init__(self, student, *args, **kwargs):
        from documents.selectors import transfers_for

        super().__init__(*args, **kwargs)
        self.student = student
        self.fields['exit_date'].initial = timezone.localdate
        self.fields['transfer_cert_log'].queryset = transfers_for(student)

    def clean_exit_date(self):
        value = self.cleaned_data['exit_date']
        if not self.student.admission_date <= value <= timezone.localdate():
            raise forms.ValidationError('Choose a date between admission and today.')
        return value


class SectionStaffForm(forms.ModelForm):
    class Meta:
        model = SectionStaffAssignment
        fields = ('teacher', 'head')
        labels = {'teacher': 'Class teacher', 'head': 'Class head'}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        active = Q(is_active=True)
        teachers = Q(profile__role='Teacher') | Q(profile__isnull=True, is_superuser=False)
        self.fields['teacher'].queryset = User.objects.filter(
            (active & teachers) | Q(pk=self.instance.teacher_id),
        ).order_by('username')
        self.fields['head'].queryset = User.objects.filter(active | Q(pk=self.instance.head_id)).order_by('username')
