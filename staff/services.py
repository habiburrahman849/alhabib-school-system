import json
import secrets
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from django.contrib.auth.models import User
from django.core.serializers.json import DjangoJSONEncoder
from django.db import IntegrityError, transaction
from django.utils import timezone

from academics.models import Section
from accounts.access import ensure_profile, school_role
from accounts.audit import record_event, snapshot
from accounts.models import UserProfile

from .exceptions import DuplicatePortalUsername, PermissionDeniedError, StaffRuleError
from .locking import lock_staff_wizard
from .models import Staff, StaffWizard, TeacherAssignment
from .selectors import assignment_records, available_teacher_accounts, duplicate_cnic, next_staff_code, username_in_use
from .wizard_forms import AttachmentsForm, BasicForm, DOCUMENTS, EducationForm, ExperienceForm, SalaryForm


ASSIGNMENT_FIELDS = ('staff_id', 'school_class_id', 'section_id', 'subject_id', 'academic_year_id')
STEP_FORMS = (BasicForm, EducationForm, ExperienceForm, SalaryForm, AttachmentsForm)
LAST_STEP = len(STEP_FORMS)
MONEY_AND_EXPERIENCE = ('basic_salary', 'allowances', 'experience_years')
ACCOUNT_FIELDS = ('staff_code', 'create_login', 'username')
AUDIT_FIELDS = ('staff_code', 'status', 'full_name', 'staff_type', 'join_date', 'qualification',
                'specialization', 'basic_salary', 'allowances', 'has_experience')


def require_admin(user):
    if not user.is_authenticated or not user.is_active or school_role(user) != 'Admin':
        raise PermissionDeniedError('Only an administrator can make this change.')


def is_linked(staff):
    return bool(staff and hasattr(staff, 'user_profile'))


def wizard_documents(staff, wizard=None):
    documents = {}
    if staff:
        for name in DOCUMENTS:
            if file := getattr(staff, name):
                documents[name] = {'path': file.name, 'filename': staff.upload_names.get(name, Path(file.name).name)}
    if wizard:
        documents.update(wizard.data.get('uploads', {}))
    return documents


def wizard_form(step, staff=None, wizard=None, *, data=None, files=None, partial=False):
    form_type = STEP_FORMS[step - 1]
    saved = wizard.data if wizard else {}
    initial = snapshot(staff, form_type.base_fields) if staff and step in (1, 2, 3) else {}
    if step == 1:
        initial['staff_code'] = staff.staff_code if staff else next_staff_code(timezone.localdate().year)
        if not staff:
            initial['join_date'] = timezone.localdate()
    if step == 3 and staff and staff.status != Staff.Status.DRAFT:
        initial['has_experience'] = 'yes' if staff.has_experience else 'no'
    if step == 4 and staff and staff.status != Staff.Status.DRAFT:
        initial = snapshot(staff, ('basic_salary', 'allowances', 'bank_name', 'bank_account_no', 'rating'))
    if step == LAST_STEP and staff:
        initial['remarks'] = staff.remarks
    initial.update(saved.get(str(step), {}))
    options = {}
    if step == 4:
        options['login_available'] = not is_linked(staff) and (not staff or staff.status != Staff.Status.INACTIVE)
        options['existing'] = bool(staff and staff.status != Staff.Status.DRAFT)
    if step == LAST_STEP:
        options['documents'] = wizard_documents(staff, wizard)
    return form_type(data, files, initial=initial, partial=partial, **options)


def validate_staff_step(form, step, staff):
    duplicate = None
    if step == 1:
        duplicate = duplicate_cnic(form.cleaned_data.get('cnic'), staff)
        if duplicate:
            form.add_error('cnic', 'This CNIC is already registered to another staff record.')
        joined = form.cleaned_data.get('join_date')
        if staff and staff.leave_date and joined and joined > staff.leave_date:
            form.add_error('join_date', 'Join date must be on or before the recorded leave date.')
        staff_type = form.cleaned_data.get('staff_type')
        if staff and staff_type and staff.status != Staff.Status.DRAFT and staff_type != staff.staff_type:
            teacher_changed = (staff.staff_type == Staff.Type.TEACHER) != (staff_type == Staff.Type.TEACHER)
            if teacher_changed and (is_linked(staff) or staff.assignments.exists() or staff.headed_sections.exists()):
                form.add_error('staff_type', 'Keep the recorded teaching role while a portal account or assignment is linked.')
    username = form.cleaned_data.get('username') if step == 4 else None
    if username and username_in_use(username):
        form.add_error('username', 'This username is already in use. Choose another username.')
    return duplicate


def save_wizard_uploads(staff, wizard, form, new_files):
    uploads = wizard.data.setdefault('uploads', {})
    for name in DOCUMENTS:
        if uploaded := form.cleaned_data.get(name):
            field = getattr(staff, name)
            original = uploaded.name
            filename = f'{uuid4().hex}{Path(original).suffix.lower()}'
            target = field.field.generate_filename(staff, filename)
            path = field.storage.save(target, uploaded, max_length=field.field.max_length)
            new_files.append((field.storage, path))
            previous = uploads.get(name, {}).get('path')
            if previous and previous != field.name:
                transaction.on_commit(lambda storage=field.storage, path=previous: storage.delete(path), robust=True)
            uploads[name] = {'path': path, 'filename': original}


def copy_wizard_fields(staff, sections):
    for section in sections:
        for name, value in section.items():
            if name in ACCOUNT_FIELDS or name in DOCUMENTS:
                continue
            if name == 'has_experience':
                value = value == 'yes'
            if name in MONEY_AND_EXPERIENCE and value is None:
                value = staff._meta.get_field(name).get_default()
            setattr(staff, name, value)


def create_portal_login(staff, username, actor):
    password = secrets.token_urlsafe(18) + 'Aa9!'
    first, _, last = staff.full_name.partition(' ')
    try:
        with transaction.atomic():
            account = User.objects.create_user(username=username, password=password, first_name=first, last_name=last,
                                               email=staff.email)
    except IntegrityError as error:
        if username_in_use(username):
            raise DuplicatePortalUsername('This username is already in use. Choose another username.') from error
        raise
    role = 'Teacher' if staff.staff_type == Staff.Type.TEACHER else 'Staff'
    profile = UserProfile.objects.create(user=account, staff=staff, role=role, must_change_password=True)
    record_event(actor, 'Create', account, after={'username': username})
    record_event(actor, 'Create', profile, after={'staff_id': staff.pk, 'role': role, 'must_change_password': True})
    return password


@dataclass
class WizardResult:
    staff: Staff | None
    wizard: StaffWizard | None
    step: int
    event: str = ''
    form: object = None
    duplicate: Staff | None = None
    password: str = ''
    username: str = ''


def process_staff_wizard(actor, pk, step, action, data, files):
    require_admin(actor)
    new_files = []
    try:
        with transaction.atomic():
            lock_staff_wizard()
            result = validate_and_save_wizard(actor, pk, step, action, data, files, new_files)
        new_files.clear()
        return result
    except DuplicatePortalUsername as error:
        wizard = StaffWizard.objects.select_related('staff').get(staff_id=pk)
        form = wizard_form(4, wizard.staff, wizard, data=wizard.data['4'])
        form.add_error('username', str(error))
        return WizardResult(wizard.staff, wizard, 4, form=form)
    finally:
        for storage, path in new_files:
            storage.delete(path)


def validate_and_save_wizard(actor, pk, step, action, data, files, new_files):
    staff = Staff.objects.select_for_update().get(pk=pk) if pk else None
    wizard = StaffWizard.objects.filter(staff=staff).first() if staff else None
    furthest = min((wizard.completed_step if wizard else 0) + 1, LAST_STEP)
    if step > furthest or (wizard and str(wizard.revision) != data.get('revision')):
        return WizardResult(staff, wizard, furthest, 'stale')
    if pk and wizard is None and data.get('revision'):
        return WizardResult(staff, wizard, 1, 'stale')
    partial = action == 'save'
    form = wizard_form(step, staff, wizard, data=data, files=files, partial=partial)
    form.is_valid()
    duplicate = validate_staff_step(form, step, staff)
    if form.errors:
        return WizardResult(staff, wizard, step, form=form, duplicate=duplicate)

    validated = []
    if action == 'finalize':
        for earlier in range(1, LAST_STEP):
            earlier_form = wizard_form(earlier, staff, wizard, data=wizard.data[str(earlier)])
            earlier_form.is_valid()
            duplicate = validate_staff_step(earlier_form, earlier, staff)
            if earlier_form.errors:
                return WizardResult(staff, wizard, earlier, form=earlier_form, duplicate=duplicate)
            validated.append(earlier_form.cleaned_data)
        if wizard.data['4'].get('create_login') == 'yes' and (is_linked(staff) or staff.status == Staff.Status.INACTIVE):
            salary = wizard_form(4, staff, wizard, data=wizard.data['4'])
            salary.add_error(None, 'Portal account availability changed. Review this step before finalizing.')
            return WizardResult(staff, wizard, 4, form=salary)

    new_staff = staff is None
    if new_staff:
        staff = Staff(status=Staff.Status.DRAFT, is_active=False, staff_code=next_staff_code(timezone.localdate().year))
    before = None if new_staff else snapshot(staff, AUDIT_FIELDS)
    if staff.status == Staff.Status.DRAFT:
        copy_wizard_fields(staff, (form.cleaned_data,))
        if new_staff:
            staff.save()
    if wizard is None:
        wizard = StaffWizard(staff=staff)

    section = {name: value for name, value in form.cleaned_data.items()
               if name not in DOCUMENTS and name != 'staff_code'}
    wizard.data[str(step)] = json.loads(json.dumps(section, cls=DjangoJSONEncoder))
    if step == LAST_STEP:
        save_wizard_uploads(staff, wizard, form, new_files)
    if action == 'finalize':
        return finalize_staff(actor, staff, wizard, before, validated, section)

    if staff.status == Staff.Status.DRAFT and not new_staff:
        staff.save()
    if partial:
        # Recheck earlier progress when a previously completed step is saved with missing fields.
        full = wizard_form(step, staff, wizard, data=section)
        if not full.is_valid():
            wizard.completed_step = min(wizard.completed_step, step - 1)
    else:
        wizard.completed_step = max(wizard.completed_step, step)
    wizard.revision += 1
    wizard.save()
    record_event(actor, 'Create' if new_staff else 'Update', staff, before=before,
                 after={**snapshot(staff, AUDIT_FIELDS), 'wizard_step': step, 'action': action})
    return WizardResult(staff, wizard, step, action)


def finalize_staff(actor, staff, wizard, before, validated, section):
    updated = [*validated, section]
    copy_wizard_fields(staff, updated)
    if staff.status == Staff.Status.DRAFT:
        staff.status, staff.is_active = Staff.Status.ACTIVE, True
    for name, entry in wizard.data.get('uploads', {}).items():
        field = getattr(staff, name)
        if (previous := field.name) and previous != entry['path']:
            transaction.on_commit(lambda storage=field.storage, path=previous: storage.delete(path), robust=True)
        setattr(staff, name, entry['path'])
        staff.upload_names[name] = entry['filename']
    username = validated[3].get('username', '')
    password = create_portal_login(staff, username, actor) if username else ''
    staff.save()
    wizard.delete()
    record_event(actor, 'Update', staff, before=before,
                 after={**snapshot(staff, AUDIT_FIELDS), 'finalized': True,
                        'documents': [name for name in DOCUMENTS if getattr(staff, name)]})
    return WizardResult(staff, None, LAST_STEP, 'finalize', password=password, username=username)


def audit_staff_print(staff, actor):
    require_admin(actor)
    with transaction.atomic():
        record_event(actor, 'Print', staff, after={'format': 'Staff profile letterhead'})


def deactivate_staff(staff, actor, leave_date):
    require_admin(actor)
    with transaction.atomic():
        staff = Staff.objects.select_for_update().get(pk=staff.pk)
        if staff.status == Staff.Status.DRAFT or not staff.join_date or not staff.join_date <= leave_date <= timezone.localdate():
            raise StaffRuleError('Choose a leave date between the join date and today.')
        if staff.is_active:
            before = snapshot(staff, ('is_active', 'status', 'leave_date'))
            staff.is_active = False
            staff.status = Staff.Status.INACTIVE
            staff.leave_date = leave_date
            staff.save(update_fields=['is_active', 'status', 'leave_date', 'updated_at'])
            record_event(actor, 'Update', staff, before=before, after=snapshot(staff, ('is_active', 'status', 'leave_date')))
        return staff


def link_teacher_account(staff, actor, *, account=None, creation_form=None):
    require_admin(actor)
    try:
        with transaction.atomic():
            staff = Staff.objects.select_for_update().get(pk=staff.pk)
            if staff.staff_type != Staff.Type.TEACHER or not staff.is_active:
                raise StaffRuleError('Only active teachers can be linked to a teacher account.')
            if hasattr(staff, 'user_profile'):
                raise StaffRuleError('This teacher already has a linked account.')
            if creation_form is not None:
                account = creation_form.save()
                record_event(actor, 'Create', account, after={'username': account.username})
            elif account is not None:
                account = available_teacher_accounts().select_for_update(of=('self',)).filter(pk=account.pk).first()
            if account is None:
                raise StaffRuleError('Choose an active teacher account that is not already linked.')
            profile, created = ensure_profile(account)
            if profile.role != 'Teacher' or profile.staff_id is not None:
                raise StaffRuleError('Choose an active teacher account that is not already linked.')
            profile.staff = staff
            if creation_form is not None:
                profile.must_change_password = True
            profile.save(update_fields=['staff', 'must_change_password', 'updated_at'])
            record_event(actor, 'Create' if created else 'Update', profile,
                         after={'staff_id': staff.pk, 'role': profile.role})
            return account
    except IntegrityError as error:
        raise StaffRuleError('That username or staff link is already in use.') from error


def save_assignment(form, actor):
    require_admin(actor)
    try:
        with transaction.atomic():
            assignment = form.save(commit=False)
            staff = Staff.objects.select_for_update().get(pk=assignment.staff_id)
            existing = TeacherAssignment.objects.select_for_update().filter(pk=assignment.pk).first()
            if staff.staff_type != Staff.Type.TEACHER or not staff.is_active:
                raise StaffRuleError('Select an active teacher.')
            if assignment.section.school_class_id != assignment.school_class_id:
                raise StaffRuleError('The section must belong to the selected class.')
            before = snapshot(existing, ASSIGNMENT_FIELDS) if existing else None
            assignment.save()
            record_event(actor, 'Update' if existing else 'Create', assignment,
                         before=before, after=snapshot(assignment, ASSIGNMENT_FIELDS))
            return assignment
    except IntegrityError as error:
        raise StaffRuleError('This teacher already has that assignment.') from error


def set_section_head(section, teacher, actor):
    require_admin(actor)
    with transaction.atomic():
        if teacher is not None:
            teacher = Staff.objects.select_for_update().get(pk=teacher.pk)
            if teacher.staff_type != Staff.Type.TEACHER or not teacher.is_active:
                raise StaffRuleError('Select an active teacher.')
        section = Section.objects.select_for_update().get(pk=section.pk)
        before = section.head_teacher_id
        section.head_teacher = teacher
        if before != section.head_teacher_id:
            section.save(update_fields=['head_teacher', 'updated_at'])
            record_event(actor, 'Update', section, before={'head_teacher_id': before},
                         after={'head_teacher_id': section.head_teacher_id})
        return section


def teacher_can_mark(staff, school_class, section, subject, academic_year):
    return assignment_records(staff=staff, year=academic_year).filter(
        school_class=school_class, section=section, subject=subject,
    ).exists()
