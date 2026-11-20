from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import re

from django.db import IntegrityError, models, transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone

from academics.models import AcademicYear
from accounts.audit import record_event

from .locking import lock_student_records
from .models import AdmissionDraft, AdmissionFeePlan, Guardian, Student, StudentEnrollment, StudentSibling, available_registration


def current_year():
    return AcademicYear.objects.filter(is_current=True).first()


def next_roll(year, school_class, section, exclude_pk=None):
    records = StudentEnrollment.objects.filter(
        academic_year=year, school_class=school_class, section=section,
    ).exclude(pk=exclude_pk)
    next_number = 1
    for number in records.order_by('roll_no').values_list('roll_no', flat=True):
        if number > next_number:
            break
        next_number += 1
    return next_number


def related_students(student):
    automatic = student.guardian.students.exclude(pk=student.pk)
    links = StudentSibling.objects.filter(Q(student=student) | Q(sibling_student=student))
    manual = [
        link.sibling_student if link.student_id == student.pk else link.student
        for link in links.select_related('student', 'sibling_student')
    ]
    return automatic, manual


def audit_change(actor, action, record, form=None):
    # Audit the record and changed field names without copying student identifiers,
    # guardian contact details, uploaded filenames, or private interaction notes.
    details = {'fields_changed': form.changed_data} if form is not None else None
    record_event(actor, action, record, after=details)


LAST_STEP = 5
BASIC_FIELDS = ('first_name', 'last_name', 'gender', 'date_of_birth', 'admission_date', 'admission_class', 'gr_no')


def registration_for(draft, info):
    admitted = info.get('admission_date')
    if draft:
        code = draft.student.registration_no
        match = re.fullmatch(r'[A-Z][A-Z0-9]*-[0-9]{3,}-([0-9]{4})', code)
        if not admitted or not match or int(match[1]) == admitted.year:
            return code
    return available_registration((admitted or timezone.localdate()).year)


def admission_duplicate(data, code, student_id=None):
    students = Student.objects.exclude(pk=student_id)
    match = students.filter(registration_no__iexact=code).first()
    if match:
        return match, 'That registration number belongs to an existing student.'
    if data.get('first_name') and data.get('father_name'):
        match = students.exclude(admission_draft__discarded=True).filter(
            first_name__iexact=data['first_name'], last_name__iexact=data.get('last_name', ''),
            father_name__iexact=data['father_name'],
        ).first()
        if match:
            return match, 'A student with the same name and father or parent name already exists.'
    return None, ''


def wizard_form(step, year, draft=None, *, data=None, files=None, partial=False):
    from .admission_forms import (
        BasicAdmissionForm, ContactAdmissionForm, DocumentAdmissionForm, FeeAdmissionForm, OtherAdmissionForm, UPLOAD_FIELDS,
    )

    initial = dict(draft.data) if draft else {}
    if 'from_another_school' not in initial and initial.get('previous_school'):
        initial['from_another_school'] = 'yes'
        if isinstance(data, dict) and draft and data is draft.data:
            data = {**data, 'from_another_school': 'yes'}
    if step == 1:
        if draft:
            initial['registration_no'] = draft.student.registration_no
        else:
            initial['registration_no'] = available_registration(timezone.localdate().year)
        form_type, options = BasicAdmissionForm, {'year': year}
    elif step == 2:
        form_type, options = ContactAdmissionForm, {}
    elif step == 3:
        form_type, options = OtherAdmissionForm, {}
    elif step == 4:
        form_type, options = FeeAdmissionForm, {}
    else:
        if draft:
            initial.update({name: getattr(draft.student, name) for name in UPLOAD_FIELDS})
        form_type, options = DocumentAdmissionForm, {'transfer': initial.get('from_another_school') == 'yes'}
    return form_type(data=data, files=files, initial=initial, partial=partial, **options)


def encode_step(info):
    from .admission_forms import UPLOAD_FIELDS

    result = {}
    for key, value in info.items():
        if key in (*UPLOAD_FIELDS, 'registration_no'):
            continue
        if isinstance(value, models.Model):
            value = value.pk
        elif isinstance(value, date):
            value = value.isoformat()
        elif isinstance(value, Decimal):
            value = str(value)
        elif isinstance(value, models.QuerySet):
            value = list(value.values_list('pk', flat=True))
        result[key] = value
    return result


@dataclass
class AdmissionResult:
    step: int
    form: object = None
    draft: AdmissionDraft | None = None
    duplicate: Student | None = None
    event: str = ''


def copy_student_fields(student, info, fields):
    for name in fields:
        if name in info:
            value = info[name]
            if name in ('is_orphan', 'is_hafiz_ul_quran'):
                value = value == 'yes'
            setattr(student, name, value)


def replace_uploads(student, form, new_files):
    from .admission_forms import UPLOAD_FIELDS

    for name in UPLOAD_FIELDS:
        if name not in form.files:
            continue
        field = getattr(student, name)
        previous = field.name
        uploaded = form.cleaned_data[name]
        field.save(uploaded.name, uploaded, save=False)
        new_files.append((field.storage, field.name))
        if previous:
            transaction.on_commit(lambda storage=field.storage, path=previous: storage.delete(path), robust=True)


def save_admission_step(actor, draft, year, step, code, form, action, new_files):
    from .admission_forms import CONTACT_FIELDS, OTHER_FIELDS

    student = draft.student if draft else Student(status=Student.Status.DRAFT)
    student.registration_no = code
    fields = {1: BASIC_FIELDS, 2: CONTACT_FIELDS, 3: OTHER_FIELDS}
    copy_student_fields(student, form.cleaned_data, fields.get(step, ()))
    if step == LAST_STEP:
        replace_uploads(student, form, new_files)
        if draft.data.get('from_another_school') != 'no' and student.character_certificate_file:
            student.character_certificate_received = True
    student.save()
    audit_change(actor, 'Update' if draft else 'Create', student, form)
    if not draft:
        draft = AdmissionDraft(student=student, academic_year=year)
    elif draft.academic_year_id is None:
        draft.academic_year = year
    draft.data.update(encode_step(form.cleaned_data))
    if step == LAST_STEP:
        draft.data.setdefault('upload_names', {}).update(form.upload_names)
    if step < LAST_STEP:
        draft.completed_step = step if action == 'next' else min(draft.completed_step, step - 1)
    draft.revision += 1
    draft.save()
    return draft


def discard_admission(actor, draft):
    from .admission_forms import UPLOAD_FIELDS

    student = draft.student
    for field in UPLOAD_FIELDS:
        file = getattr(student, field)
        if file:
            transaction.on_commit(lambda storage=file.storage, path=file.name: storage.delete(path), robust=True)
            setattr(student, field, None)
    student.character_certificate_received = False
    student.save(update_fields=[*UPLOAD_FIELDS, 'character_certificate_received', 'updated_at'])
    draft.data = {}
    draft.discarded = True
    draft.revision += 1
    draft.save()
    record_event(actor, 'Update', student, after={'draft_discarded': True})


def finalize_admission(actor, draft, documents, new_files):
    from fees.services import generate_admission_invoices

    from .admission_forms import CONTACT_FIELDS, FEE_FIELDS, GUARDIAN_FIELDS, OTHER_FIELDS, ZERO

    validated = {}
    for step in range(1, LAST_STEP):
        stage = wizard_form(step, draft.academic_year, draft, data=draft.data)
        if not stage.is_valid():
            return AdmissionResult(step, stage, draft)
        validated.update(stage.cleaned_data)
    student = draft.student
    duplicate, error = admission_duplicate(validated, student.registration_no, student.pk)
    if duplicate:
        documents.add_error(None, error)
        return AdmissionResult(LAST_STEP, documents, draft, duplicate)

    guardian = validated.get('existing_guardian') if validated['guardian_mode'] == 'existing' else None
    if not guardian:
        guardian = Guardian.objects.create(
            **{field: validated[f'guardian_{field}'] for field in GUARDIAN_FIELDS}, address=validated['home_address'],
        )
        audit_change(actor, 'Create', guardian)
    copy_student_fields(student, validated, (*BASIC_FIELDS, *CONTACT_FIELDS, *OTHER_FIELDS))
    replace_uploads(student, documents, new_files)
    if validated['from_another_school'] == 'yes' and student.character_certificate_file:
        student.character_certificate_received = True
    student.guardian = guardian
    student.status = Student.Status.ACTIVE
    student.save()
    fee_plan = AdmissionFeePlan.objects.create(
        student=student, **{key: validated[key] or ZERO for key in FEE_FIELDS},
        concession_reason=validated['concession_reason'],
    )
    audit_change(actor, 'Create', fee_plan)
    if validated['sibling_check'] == 'yes':
        for sibling in validated['siblings'].exclude(guardian=guardian):
            first, second = sorted((student.pk, sibling.pk))
            link, created = StudentSibling.objects.get_or_create(student_id=first, sibling_student_id=second)
            if created:
                audit_change(actor, 'Create', link)
    year = draft.academic_year
    school_class, section = validated['admission_class'], validated['section']
    placement = StudentEnrollment.objects.create(
        student=student, academic_year=year, school_class=school_class, section=section,
        roll_no=validated['roll_no'] or next_roll(year, school_class, section),
    )
    audit_change(actor, 'Create', placement)
    generate_admission_invoices(student, actor, enrollment=placement, plan=fee_plan)
    record_event(actor, 'Update', student, before={'status': Student.Status.DRAFT}, after={'status': Student.Status.ACTIVE})
    draft.data = {}
    draft.revision += 1
    draft.save(update_fields=['data', 'revision'])
    return AdmissionResult(LAST_STEP, documents, draft, event='finalized')


def process_admission(actor, pk, step, action, data, files):
    new_files = []
    try:
        with transaction.atomic():
            lock_student_records()
            draft = AdmissionDraft.objects.select_related('student', 'academic_year').filter(student_id=pk).first() if pk else None
            if pk and (draft is None or draft.discarded):
                raise Http404
            if draft and draft.student.status != Student.Status.DRAFT:
                return AdmissionResult(LAST_STEP, draft=draft, event='finalized')
            max_step = min(draft.completed_step + 1, LAST_STEP) if draft else 1
            if step < 1 or step > max_step:
                raise Http404
            if draft and data.get('revision', str(draft.revision)) != str(draft.revision):
                return AdmissionResult(max_step, draft=draft, event='stale')
            if action == 'discard' and draft:
                discard_admission(actor, draft)
                return AdmissionResult(step, draft=draft, event='discarded')
            if action not in ({'next', 'save'} if step < LAST_STEP else {'save', 'finalize'}):
                raise Http404
            year = (draft.academic_year if draft else None) or current_year()
            form = wizard_form(step, year, draft, data=data, files=files, partial=action == 'save')
            if not form.is_valid():
                return AdmissionResult(step, form, draft)
            if action == 'finalize':
                return finalize_admission(actor, draft, form, new_files)
            code = registration_for(draft, form.cleaned_data)
            candidate = {**(draft.data if draft else {}), **encode_step(form.cleaned_data)}
            duplicate, error = admission_duplicate(candidate, code, draft.student_id if draft else None)
            if duplicate:
                form.add_error(None, error)
                return AdmissionResult(step, form, draft, duplicate)
            draft = save_admission_step(actor, draft, year, step, code, form, action, new_files)
            return AdmissionResult(step, form, draft, event=action)
    except Exception:
        for storage, path in new_files:
            storage.delete(path)
        raise


def student_edit(actor, pk, data=None, files=None):
    from .admission_forms import FEE_FIELDS, UPLOAD_FIELDS, ZERO, FeeAdmissionForm
    from .forms import EnrollmentForm, GuardianForm, StudentEditForm, StudentSiblingEditForm

    previous_uploads = {}
    try:
        with transaction.atomic():
            if data is not None:
                lock_student_records()
            student = get_object_or_404(Student.objects.exclude(status=Student.Status.DRAFT)
                                        .select_related('guardian'), pk=pk)
            previous_uploads = {name: getattr(student, name) for name in UPLOAD_FIELDS}
            form = StudentEditForm(data, files, instance=student)
            editing_guardian = data is not None and 'edit_guardian' in data
            guardian_form = GuardianForm(data if editing_guardian else None, instance=student.guardian,
                                         prefix='contact', strict_contact=True)
            bound_placement = data is not None and 'edit_placement' in data
            bound_fees = data is not None and 'edit_fees' in data
            enrollments = student.enrollments.select_related('academic_year')
            draft = AdmissionDraft.objects.filter(student=student).first()
            placement = enrollments.filter(academic_year_id=draft.academic_year_id).first() if draft else None
            placement = placement or enrollments.order_by('academic_year__start_date', 'pk').first()
            placement_form = EnrollmentForm(data if bound_placement else None, instance=placement, student=student,
                                            year=current_year(), prefix='placement')
            plan = AdmissionFeePlan.objects.filter(student=student).first()
            fee_form = FeeAdmissionForm(data if bound_fees else None, prefix='fees',
                                        initial={key: getattr(plan, key) for key in (*FEE_FIELDS, 'concession_reason')}
                                        if plan else {})
            bound_siblings = data is not None and 'edit_siblings' in data
            siblings = StudentSiblingEditForm(student, data if bound_siblings else None, prefix='links')
            context = {'student': student, 'form': form, 'guardian_form': guardian_form,
                       'placement_form': placement_form, 'fee_form': fee_form, 'siblings_form': siblings,
                       'has_placement': bool(placement), 'has_fee_plan': bool(plan)}
            if data is None:
                return context, False
            optional = [(editing_guardian, guardian_form), (bound_placement, placement_form),
                        (bound_fees, fee_form), (bound_siblings, siblings)]
            if not all([form.is_valid(), *(not enabled or extra.is_valid() for enabled, extra in optional)]):
                return context, False
            if editing_guardian and form.cleaned_data['guardian'].pk != guardian_form.instance.pk:
                form.add_error('guardian', 'Save the new guardian assignment before editing their details here.')
                return context, False
            guardian = guardian_form.instance if editing_guardian else form.cleaned_data['guardian']
            if student.is_orphan and (not guardian.full_name.strip() or not guardian.relation
                                     or (guardian.relation == 'Other' and not guardian.relation_other.strip())):
                form.add_error('guardian', 'An orphan’s record requires a guardian name and guardian role.')
                return context, False
            if guardian.relation == 'Father':
                student.father_name = guardian.full_name
            conflicting, error = admission_duplicate({'first_name': student.first_name, 'last_name': student.last_name,
                                                      'father_name': student.father_name}, student.registration_no, pk)
            if conflicting:
                form.add_error(None, error)
                return context, False
            if editing_guardian and guardian_form.has_changed():
                guardian_form.save()
                audit_change(actor, 'Update', guardian, guardian_form)
            if form.has_changed() or (editing_guardian and guardian_form.has_changed()):
                form.save()
                audit_change(actor, 'Update', student, form)
                for name, old in previous_uploads.items():
                    if old and old.name != getattr(student, name).name:
                        transaction.on_commit(lambda file=old: file.storage.delete(file.name), robust=True)
            if bound_placement and (not placement or placement_form.has_changed()):
                saved = placement_form.save()
                audit_change(actor, 'Update' if placement else 'Create', saved, placement_form)
                if draft and draft.academic_year_id != saved.academic_year_id:
                    draft.academic_year_id = saved.academic_year_id
                    draft.save(update_fields=['academic_year'])
            if bound_fees and (not plan or fee_form.has_changed()):
                saved, created = AdmissionFeePlan.objects.update_or_create(student=student, defaults={
                    **{name: fee_form.cleaned_data[name] or ZERO for name in FEE_FIELDS},
                    'concession_reason': fee_form.cleaned_data['concession_reason'],
                })
                audit_change(actor, 'Create' if created else 'Update', saved, fee_form)
            if bound_siblings and siblings.has_changed():
                save_manual_siblings(actor, student, siblings.cleaned_data['siblings'])
            return context, True
    except Exception as error:
        for name, old in previous_uploads.items():
            uploaded = getattr(student, name)
            if uploaded and uploaded.name != old.name and uploaded._committed:
                uploaded.storage.delete(uploaded.name)
        if isinstance(error, IntegrityError):
            form.add_error(None, 'The record conflicts with an existing registration or enrollment.')
            return context, False
        raise


def save_manual_siblings(actor, student, selected):
    ids = {sibling.pk for sibling in selected if sibling.guardian_id != student.guardian_id}
    existing = StudentSibling.objects.filter(Q(student=student) | Q(sibling_student=student))
    for link in existing:
        related = link.sibling_student_id if link.student_id == student.pk else link.student_id
        if related in ids:
            ids.remove(related)
        else:
            record_event(actor, 'Delete', link)
            link.delete()
    for related in ids:
        first, second = sorted((student.pk, related))
        link = StudentSibling.objects.create(student_id=first, sibling_student_id=second)
        audit_change(actor, 'Create', link)
