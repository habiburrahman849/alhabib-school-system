from pathlib import Path
from uuid import uuid4

from PIL import Image
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from accounts.access import school_role
from accounts.audit import record_event
from exams.models import Exam, ExamResult
from exams.selectors import result_subjects
from fees.selectors import school_letterhead
from fees.services import (
    DOCUMENT_CHARGES, configured_document_fee, create_fine_invoice, get_or_create_document_invoice, invoice_balance,
    lock_fee_generation, student_dues,
)
from finance.exceptions import FinanceError
from finance.money import ZERO
from finance.services import checked_amount
from students.locking import lock_student_records
from students.models import Student, StudentEnrollment, StudentExit
from students.services import next_roll

from .exceptions import DocumentError, DocumentFeePending, DuesPending
from .models import DisciplineCase, DocumentLog, Promotion
from .selectors import (
    document_exam_options, document_result, final_exams, final_results, next_year, promotion_minimum, promotions,
    record_enrollment, slip_schedule, student_exits, teacher_reports_enrollment, transfers_for,
)


DUES_GATED = frozenset((DocumentLog.Type.STUDENT_CARD, DocumentLog.Type.DMC, DocumentLog.Type.ROLL_SLIP))
PERMISSION_IMAGE_TYPES = {'.jpg': 'JPEG', '.png': 'PNG'}
MAX_PERMISSION_SIZE = 5 * 1024 * 1024


def user_role(user):
    if not user or not user.is_authenticated or not user.is_active:
        raise PermissionDenied
    return school_role(user)


def require_admin(user):
    if user_role(user) != 'Admin':
        raise PermissionDenied


def validate_permission_file(upload):
    extension = Path(upload.name).suffix.lower()
    if upload.size > MAX_PERMISSION_SIZE:
        raise DocumentError('Written permission must be 5 MB or smaller.', 'override_file')
    valid = False
    try:
        upload.seek(0)
        if extension == '.pdf':
            valid = upload.read(5) == b'%PDF-'
        elif extension in PERMISSION_IMAGE_TYPES:
            with Image.open(upload) as image:
                valid = image.format == PERMISSION_IMAGE_TYPES[extension]
                image.verify()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        valid = False
    finally:
        upload.seek(0)
    if not valid:
        raise DocumentError('Upload a valid PDF, JPG, or PNG written permission file.', 'override_file')
    return extension


def academic_print_context(student, doc_type, exam, day):
    if doc_type == DocumentLog.Type.DMC:
        result = document_result(student, exam)
        if result is None:
            raise DocumentError('A finalized result for this student is required to issue a mark sheet.', 'exam')
        data = {
            'exam_name': result.exam.name, 'percentage': str(result.percentage), 'grade': result.grade,
            'result': result.result_status, 'total_obtained': str(result.total_obtained),
            'total_max': str(result.total_max), 'class_rank': result.class_rank, 'section_rank': result.section_rank,
            'subjects': [
                {'name': str(schedule.subject), 'maximum': schedule.total_marks, 'pass_marks': schedule.pass_marks,
                 'score': ('Absent' if mark.is_absent else str(mark.obtained_marks)) if mark else '0 · Unentered'}
                for schedule, mark in result_subjects(result)
            ],
        }
        return result.enrollment, result.exam, data
    if doc_type == DocumentLog.Type.ROLL_SLIP:
        if exam is None:
            options = document_exam_options(student)
            exam = options.filter(end_date__gte=day).order_by('start_date', 'pk').first() or options.first()
        if exam is None:
            raise DocumentError('Schedule an exam for this student’s class first.', 'exam')
        enrollment, subjects = slip_schedule(student, exam)
        if enrollment is None or not subjects:
            raise DocumentError('The selected exam has no schedule for this student’s placement.', 'exam')
        return enrollment, exam, {'exam_name': exam.name, 'subjects': [
            {'name': str(schedule.subject), 'date': schedule.exam_date.isoformat()} for schedule in subjects
        ]}
    return record_enrollment(student, day), None, {}


def document_print_data(student, enrollment, extra, exit_entry=None):
    data = {
        'school': school_letterhead(), 'name': student.full_name, 'registration_no': student.registration_no,
        'father_name': student.father_name, 'admission_date': student.admission_date.isoformat() if student.admission_date else '',
        'class_name': str(enrollment.school_class) if enrollment else str(student.admission_class or ''),
        'section': enrollment.section.section_name if enrollment else '',
        'year': enrollment.academic_year.year_name if enrollment else '',
        'roll': enrollment.roll_no if enrollment else None,
        'student_status': student.get_status_display(), **extra,
    }
    if exit_entry:
        data['exit'] = {'date': exit_entry.exit_date.isoformat(), 'type': exit_entry.get_exit_type_display(),
                        'new_school': exit_entry.new_school}
    return data


def issue_document(student, doc_type, user, override_file=None, override_reason='', *, exam=None, remarks='', exit_entry=None):
    require_admin(user)
    if doc_type not in DocumentLog.Type.values:
        raise DocumentError('Choose a document type.', 'document_type')
    saved_path = ''
    charge_pending = None
    try:
        with transaction.atomic():
            student = Student.objects.select_for_update(no_key=True, of=('self',)).select_related('admission_class').get(pk=student.pk)
            if student.status == Student.Status.DRAFT:
                raise DocumentError('Finalize the student’s admission before issuing documents.')
            lock_fee_generation()
            if doc_type == DocumentLog.Type.TRANSFER:
                exits = student_exits(student).select_for_update(of=('self',))
                if exit_entry is not None:
                    exit_entry = exits.filter(pk=exit_entry.pk).first()
                    if exit_entry is None:
                        raise DocumentError('Choose an exit record belonging to this student.', 'exit_entry')
                    if exit_entry.transfer_cert_log_id is not None:
                        return exit_entry.transfer_cert_log
                else:
                    exit_entry = exits.filter(transfer_cert_log__isnull=True).first()
            else:
                exit_entry = None
            dues = student_dues(student.pk)
            reason = (override_reason or '').strip()
            override = doc_type in DUES_GATED and dues > ZERO
            extension = ''
            if override:
                if not override_file or not reason:
                    raise DuesPending(dues)
                extension = validate_permission_file(override_file)
            today = timezone.localdate()
            enrollment, selected_exam, extra = academic_print_context(
                student, doc_type, exam, exit_entry.exit_date if exit_entry else today,
            )
            fee = None
            if doc_type in DOCUMENT_CHARGES:
                if enrollment is None and configured_document_fee(doc_type) > ZERO:
                    raise DocumentError('Create an enrollment before billing this document.')
                if enrollment is not None:
                    fee = get_or_create_document_invoice(enrollment, doc_type, today, user)
            if fee is not None and (balance := invoice_balance(fee)) > ZERO:
                charge_pending = DocumentFeePending(fee, balance)
            else:
                log = DocumentLog(
                    student=student, document_type=doc_type, issue_date=today, issued_by=user, fee_invoice=fee,
                    dues_at_issue=dues, overridden_by=user if override else None, override_reason=reason if override else '',
                    remarks=(remarks or '').strip(), enrollment=enrollment, exam=selected_exam,
                    print_data=document_print_data(student, enrollment, extra, exit_entry),
                )
                if override:
                    log.override_file.save(f'{uuid4().hex}{extension}', override_file, save=False)
                    saved_path = log.override_file.name
                log.save()
                if exit_entry:
                    link_transfer(exit_entry, log, user)
                record_event(user, 'Override' if override else 'Print', log, after={
                    'document_type': doc_type, 'student_id': student.pk, 'dues_at_issue': dues,
                    'fee_invoice_id': log.fee_invoice_id, 'written_permission': override,
                })
                return log
    except Exception:
        if saved_path:
            DocumentLog._meta.get_field('override_file').storage.delete(saved_path)
        raise
    # A pending charge stays available to the cashier after the issuance request ends.
    raise charge_pending


def link_transfer(exit_entry, log, user):
    with transaction.atomic():
        exit_entry.transfer_cert_log = log
        exit_entry.save(update_fields=['transfer_cert_log'])
        record_event(user, 'Update', exit_entry, after={'transfer_cert_log_id': log.pk})


def record_student_exit(student, exit_date, exit_type, reason, new_school, user, transfer_cert_log=None):
    require_admin(user)
    with transaction.atomic():
        lock_student_records()
        student = Student.objects.select_for_update(no_key=True).get(pk=student.pk)
        if student.status == Student.Status.DRAFT or not student.admission_date <= exit_date <= timezone.localdate():
            raise DocumentError('Choose an exit date between admission and today.', 'exit_date')
        if exit_type not in StudentExit.Type.values or not (reason or '').strip():
            raise DocumentError('Select an exit type and provide a reason.')
        if transfer_cert_log and not transfers_for(student).filter(pk=transfer_cert_log.pk).exists():
            raise DocumentError('Choose this student’s Transfer Certificate.', 'transfer_cert_log')
        entry = StudentExit.objects.create(
            student=student, exit_type=exit_type, exit_date=exit_date, reason=reason.strip(), new_school=new_school or '',
            recorded_by=user, transfer_cert_log=transfer_cert_log,
        )
        record_event(user, 'Create', entry, after={'exit_type': entry.exit_type, 'exit_date': entry.exit_date,
                                                   'transfer_cert_log_id': entry.transfer_cert_log_id})
        if student_exits(student).first().pk == entry.pk and student.status != entry.student_status:
            previous = student.status
            student.status = entry.student_status
            student.save(update_fields=['status', 'updated_at'])
            record_event(user, 'Update', student, before={'status': previous}, after={'status': student.status})
        return entry


def checked_fine(value):
    try:
        return checked_amount(value if value is not None else ZERO, allow_zero=True)
    except FinanceError as error:
        raise DocumentError(str(error), 'fine_amount') from error


def propose_discipline_case(enrollment, case_date, description, user, fine_amount=ZERO, action_taken=''):
    role = user_role(user)
    if role not in ('Admin', 'Teacher'):
        raise PermissionDenied
    with transaction.atomic():
        if role == 'Teacher' and not teacher_reports_enrollment(user, enrollment):
            raise PermissionDenied('You can propose cases only for your assigned sections.')
        if not (description or '').strip():
            raise DocumentError('Describe the case.', 'description')
        if enrollment.student.status == Student.Status.DRAFT or not enrollment.student.admission_date <= case_date <= timezone.localdate():
            raise DocumentError('Choose a case date between admission and today.', 'case_date')
        case = DisciplineCase.objects.create(
            enrollment=enrollment, case_date=case_date, description=description.strip(), reported_by=user,
            fine_amount=checked_fine(fine_amount), action_taken=(action_taken or '').strip() if role == 'Admin' else '',
        )
        record_event(user, 'Create', case, after={'status': case.status, 'fine_amount': case.fine_amount})
        return verify_discipline_case(case, user) if role == 'Admin' else case


def verify_discipline_case(case, user, *, fine_amount=None, action_taken=None):
    require_admin(user)
    with transaction.atomic():
        case = DisciplineCase.objects.select_for_update().get(pk=case.pk)
        if case.status == DisciplineCase.Status.VERIFIED:
            return case
        if case.status != DisciplineCase.Status.PROPOSED:
            raise DocumentError('Only proposed cases can be verified.')
        if fine_amount is not None:
            case.fine_amount = checked_fine(fine_amount)
        if action_taken is not None:
            case.action_taken = action_taken.strip()
        case.fine_invoice = create_fine_invoice(case, user) if case.fine_amount > ZERO else None
        case.status, case.verified_by, case.verified_at = DisciplineCase.Status.VERIFIED, user, timezone.now()
        case.save(update_fields=['status', 'verified_by', 'verified_at', 'fine_amount', 'fine_invoice', 'action_taken'])
        record_event(user, 'Update', case, before={'status': DisciplineCase.Status.PROPOSED}, after={
            'status': case.status, 'fine_amount': case.fine_amount, 'fine_invoice_id': case.fine_invoice_id,
        })
        return case


def review_discipline_case(case, user, decision, action_taken=''):
    require_admin(user)
    with transaction.atomic():
        case = DisciplineCase.objects.select_for_update().get(pk=case.pk)
        transitions = {
            DisciplineCase.Status.REJECTED: DisciplineCase.Status.PROPOSED,
            DisciplineCase.Status.RESOLVED: DisciplineCase.Status.VERIFIED,
        }
        if transitions.get(decision) != case.status:
            raise DocumentError('This decision is unavailable for the current case status.')
        before = case.status
        if action_taken.strip():
            case.action_taken = action_taken.strip()
        case.status = decision
        if decision == DisciplineCase.Status.REJECTED:
            case.verified_by, case.verified_at = user, timezone.now()
        case.save(update_fields=['status', 'action_taken', 'verified_by', 'verified_at'])
        record_event(user, 'Update', case, before={'status': before}, after={'status': decision})
        return case


def suggest_promotion(enrollment, exam=None, *, result=None, minimum=None):
    if result is None:
        result = final_results(enrollment, exam).first()
    if minimum is None:
        minimum = promotion_minimum()
    if result and result.result_status == ExamResult.Status.PASS and result.percentage >= minimum:
        return Promotion.Decision.PROMOTED
    return Promotion.Decision.DETAINED


def approve_promotion(enrollment, decision, to_class, to_section, exam, user, remarks=''):
    require_admin(user)
    with transaction.atomic():
        lock_student_records()
        enrollment = StudentEnrollment.objects.select_for_update(of=('self',)).select_related('academic_year', 'school_class').get(
            pk=enrollment.pk,
        )
        student = Student.objects.select_for_update(no_key=True).get(pk=enrollment.student_id)
        if decision not in Promotion.Decision.values:
            raise DocumentError('Choose Promoted or Detained.', 'decision')
        if (student.status != Student.Status.ACTIVE or enrollment.result == StudentEnrollment.Result.LEFT):
            raise DocumentError('Only active students with an eligible enrollment can be approved.')
        if exam and not final_exams(enrollment.academic_year).filter(pk=exam.pk).exists():
            raise DocumentError('Choose a finalized Final Term exam for the selected year.', 'exam')
        if decision == Promotion.Decision.DETAINED:
            to_class = to_class or enrollment.school_class
            to_section = to_section or enrollment.section
            if to_class != enrollment.school_class:
                raise DocumentError('For Detained, choose a section in the student’s current class.', 'to_class')
        elif to_class == enrollment.school_class:
            raise DocumentError('For Promoted, choose a different destination class.', 'to_class')
        if not to_class or not to_class.is_active:
            raise DocumentError('Choose an active destination class.', 'to_class')
        if not to_section or not to_section.is_active or to_section.school_class_id != to_class.pk:
            raise DocumentError('Choose an active section in the destination class.', 'to_section')
        previous = promotions().filter(from_enrollment=enrollment).first()
        if previous:
            if (previous.decision == decision and previous.based_on_exam_id == (exam.pk if exam else None)
                and previous.to_enrollment and previous.to_enrollment.school_class_id == to_class.pk
                and previous.to_enrollment.section_id == to_section.pk):
                return previous
            raise DocumentError('A promotion decision has already been recorded for this enrollment.')
        year = next_year(enrollment.academic_year)
        if year is None:
            raise DocumentError('Create the next academic year in Academics before approving.')
        target = StudentEnrollment.objects.filter(student=student, academic_year=year).first()
        if target and (target.school_class_id != to_class.pk or target.section_id != to_section.pk):
            raise DocumentError('The student already has a different placement in the next academic year.')
        if target is None:
            target = StudentEnrollment.objects.create(student=student, academic_year=year, school_class=to_class,
                                                       section=to_section, roll_no=next_roll(year, to_class, to_section))
            record_event(user, 'Create', target, after={'roll_no': target.roll_no, 'reason': 'Promotion decision'})
        before = enrollment.result
        enrollment.result = decision
        enrollment.save(update_fields=['result', 'updated_at'])
        record_event(user, 'Update', enrollment, before={'result': before}, after={'result': decision})
        record = Promotion.objects.create(student=student, from_enrollment=enrollment, to_enrollment=target,
                                          decision=decision, based_on_exam=exam, approved_by=user,
                                          approved_at=timezone.now(), remarks=(remarks or '').strip())
        record_event(user, 'Create', record, after={'decision': decision, 'from_enrollment_id': enrollment.pk,
                                                     'to_enrollment_id': target.pk, 'exam_id': record.based_on_exam_id})
        return record
