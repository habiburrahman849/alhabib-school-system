import json
from calendar import monthrange
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

import numpy as np
import pandas as pd
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from accounts.access import school_role
from accounts.audit import record_event, snapshot
from accounts.models import AuditLog
from attendance.selectors import expected_daily_hours
from staff.selectors import teacher_staff
from staff.services import teacher_can_mark
from .exceptions import ExamAccessDenied, ExamError, ExamLocked
from .models import Exam, ExamResult, ExamSubject, GradingScale, Mark, TeacherRanking, WeeklyTest
from .selectors import (
    attendance_totals, current_year, enrollments_for_marks, grading_scales, holiday_dates, leaderboard_schedules, leaderboard_values,
    mark_values, schedule_values, scheduled_sections, scheduled_subjects, teachers_for_month, weekly_assignments,
    weekly_test_totals, weekly_tests,
)


ZERO = Decimal('0.00')
CENT = Decimal('0.01')
HUNDRED = Decimal('100')
EXAM_FIELDS = ('name', 'exam_type', 'academic_year_id', 'start_date', 'end_date', 'is_active')
SCHEDULE_FIELDS = ('school_class_id', 'subject_id', 'total_marks', 'pass_marks', 'exam_date')
MARK_FIELDS = ('obtained_marks', 'is_absent', 'entered_by_id')
DEFAULT_GRADES = (
    ('90.00', '100.00', 'A+', 'Outstanding'), ('80.00', '89.99', 'A', 'Excellent'),
    ('70.00', '79.99', 'B', 'Very good'), ('60.00', '69.99', 'C', 'Good'),
    ('50.00', '59.99', 'D', 'Satisfactory'), ('40.00', '49.99', 'E', 'Needs improvement'),
    ('0.00', '39.99', 'F', 'Below grade threshold'),
)


def authorized_role(user):
    if not user or not user.is_authenticated or not user.is_active:
        raise ExamAccessDenied
    return school_role(user)


def require_admin(user):
    if authorized_role(user) != 'Admin':
        raise ExamAccessDenied


def lock_exam_jobs():
    if connection.vendor == 'postgresql':
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(%s, %s)', [41268, 5])


def exam_for_update(exam):
    record = Exam.objects.select_for_update().get(pk=exam.pk)
    if record.is_locked:
        raise ExamLocked('This exam is finalized and locked.')
    return record


def save_exam(user, data, exam=None):
    require_admin(user)
    try:
        with transaction.atomic():
            record = exam_for_update(exam) if exam else Exam()
            before = snapshot(record, EXAM_FIELDS) if exam else None
            for field in EXAM_FIELDS:
                key = field.removesuffix('_id')
                setattr(record, key, data[key])
            if not record.academic_year.start_date <= record.start_date <= record.end_date <= record.academic_year.end_date:
                raise ExamError('Keep both exam dates within the selected academic year, in order.', 'end_date')
            if exam and record.scheduled_subjects.exists():
                if record.academic_year_id != before['academic_year_id'] or record.exam_type != before['exam_type']:
                    raise ExamError('The year and exam type are fixed once subjects have been scheduled.')
                if record.scheduled_subjects.exclude(exam_date__range=(record.start_date, record.end_date)).exists():
                    raise ExamError('The new dates must include every scheduled subject.', 'end_date')
            record.save()
            record_event(user, 'Update' if exam else 'Create', record, before=before, after=snapshot(record, EXAM_FIELDS))
            return record
    except IntegrityError as error:
        raise ExamError('This exam session already exists.') from error


def save_schedule(user, exam, data, schedule=None):
    require_admin(user)
    try:
        with transaction.atomic():
            exam = exam_for_update(exam)
            record = ExamSubject.objects.get(pk=schedule.pk, exam=exam) if schedule else ExamSubject(exam=exam)
            before = snapshot(record, SCHEDULE_FIELDS) if schedule else None
            for field in SCHEDULE_FIELDS:
                key = field.removesuffix('_id')
                setattr(record, key, data[key])
            if not exam.start_date <= record.exam_date <= exam.end_date:
                raise ExamError('Choose a date within this exam session.', 'exam_date')
            if not 0 <= record.pass_marks <= record.total_marks <= 9999:
                raise ExamError('Pass marks must be between zero and the total marks.', 'pass_marks')
            if before:
                saved_marks = Mark.objects.filter(exam=exam, enrollment__school_class_id=before['school_class_id'],
                                                  subject_id=before['subject_id'])
                identity_changed = (before['school_class_id'], before['subject_id']) != (record.school_class_id, record.subject_id)
                if identity_changed and (saved_marks.exists() or weekly_tests().filter(
                    exam=exam, school_class_id=before['school_class_id'], subject_id=before['subject_id'],
                ).exists()):
                    raise ExamError('The class and subject are fixed after marks or weekly tests have been linked.')
                if saved_marks.filter(obtained_marks__gt=record.total_marks).exists():
                    raise ExamError('The new total is lower than a recorded mark.', 'total_marks')
            record.save()
            record_event(user, 'Update' if schedule else 'Create', record,
                         before=before, after=snapshot(record, SCHEDULE_FIELDS))
            return record
    except IntegrityError as error:
        raise ExamError('This subject is already scheduled for the class.', 'subject') from error


def save_grade(user, data, grade=None):
    require_admin(user)
    with transaction.atomic():
        lock_exam_jobs()
        fields = ('min_percent', 'max_percent', 'grade', 'remarks')
        record = GradingScale.objects.get(pk=grade.pk) if grade else GradingScale()
        before = snapshot(record, fields) if grade else None
        for field in fields:
            setattr(record, field, data[field])
        if not ZERO <= record.min_percent <= record.max_percent <= HUNDRED:
            raise ExamError('Grade bounds must be in order and between 0 and 100.', 'max_percent')
        if grading_scales().exclude(pk=record.pk).filter(
            min_percent__lte=record.max_percent, max_percent__gte=record.min_percent,
        ).exists():
            raise ExamError('This range overlaps another grade.', 'min_percent')
        record.save()
        record_event(user, 'Update' if grade else 'Create', record, before=before, after=snapshot(record, fields))
        return record


def require_mark_access(user, exam, school_class, section, subject, staff=None):
    role = authorized_role(user)
    if role == 'Admin':
        return None
    teacher = staff if staff is not None else teacher_staff(user)
    if (
        role != 'Teacher' or not teacher or not teacher.is_active or not exam.is_active
        or not teacher_can_mark(teacher, school_class, section, subject, exam.academic_year)
    ):
        raise ExamAccessDenied('You can enter marks only for your assigned class, section, subject, and year.')
    return teacher


def row_id(row, field):
    value = row.get(f'{field}_id', row.get(field))
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        return int(value)
    return getattr(value, 'pk', value) if not isinstance(value, str) else None


def checked_mark(raw, absent, maximum):
    if absent:
        if raw not in (None, ''):
            raise ExamError('Clear the mark when a student is marked absent.')
        return None
    try:
        if not isinstance(raw, (Decimal, str, int)) or isinstance(raw, bool):
            raise InvalidOperation
        score = Decimal(raw)
        if not score.is_finite() or not ZERO <= score <= maximum:
            raise InvalidOperation
    except (InvalidOperation, ValueError) as error:
        raise ExamError(f'Enter a mark from 0 to {maximum}, or mark the student absent.') from error
    return score.quantize(CENT, rounding=ROUND_HALF_UP)


def save_marks(user, exam, rows):
    """Save a batch of enrollment/subject pairs with obtained_marks or is_absent."""
    role = authorized_role(user)
    if role not in ('Admin', 'Teacher'):
        raise ExamAccessDenied
    with transaction.atomic():
        exam = Exam.objects.select_for_update().get(pk=exam.pk)
        teacher = teacher_staff(user) if role == 'Teacher' else None
        rows = list(rows)
        enrollments = enrollments_for_marks(exam, {row_id(row, 'enrollment') for row in rows})
        by_id = {row.pk: row for row in enrollments}
        schedules = {(row.school_class_id, row.subject_id): row for row in scheduled_subjects(exam)}
        entered, credited, accesses = set(), set(), set()
        prepared = []
        for row in rows:
            enrollment_id, subject_id = row_id(row, 'enrollment'), row_id(row, 'subject')
            enrollment = by_id.get(enrollment_id)
            schedule = schedules.get((enrollment.school_class_id, subject_id)) if enrollment else None
            if not schedule:
                if role == 'Teacher':
                    raise ExamAccessDenied
                raise ExamError('This enrollment and subject are outside the exam schedule.')
            slot = (schedule.school_class_id, enrollment.section_id, schedule.subject_id)
            if slot not in accesses:
                require_mark_access(user, exam, schedule.school_class, enrollment.section, schedule.subject, teacher)
                if not scheduled_sections(schedule).filter(pk=enrollment.section_id).exists():
                    if role == 'Teacher':
                        raise ExamAccessDenied
                    raise ExamError('This weekly test is scheduled for a different section.')
                accesses.add(slot)
            key = (enrollment_id, subject_id)
            if key in entered:
                raise ExamError('Enter only one mark per student and subject.')
            entered.add(key)
            prepared.append((row, enrollment, schedule, slot))
        if exam.is_locked:
            raise ExamLocked('This exam is finalized and locked.')
        changes = 0
        for row, enrollment, schedule, slot in prepared:
            subject_id = schedule.subject_id
            absent = bool(row.get('is_absent', False))
            score = checked_mark(row.get('obtained_marks'), absent, schedule.total_marks)
            before_record = Mark.objects.filter(exam=exam, enrollment=enrollment, subject_id=subject_id).first()
            if before_record is None or (before_record.obtained_marks, before_record.is_absent) != (score, absent):
                before = snapshot(before_record, MARK_FIELDS) if before_record else None
                mark, created = Mark.objects.update_or_create(
                    exam=exam, enrollment=enrollment, subject_id=subject_id,
                    defaults={'obtained_marks': score, 'is_absent': absent, 'entered_by': user},
                )
                record_event(user, 'Create' if created else 'Update', mark, before=before, after=snapshot(mark, MARK_FIELDS))
                changes += 1
            if exam.exam_type == Exam.Type.WEEKLY:
                credited.add(slot)
        for class_id, section_id, subject_id in sorted(credited):
            linked = weekly_tests(teacher).filter(exam=exam, school_class_id=class_id, section_id=section_id,
                                                subject_id=subject_id).exclude(status=WeeklyTest.Status.DONE)
            for slot in linked.select_for_update(of=('self',)):
                before = slot.status
                slot.status = WeeklyTest.Status.DONE
                slot.save(update_fields=['status'])
                record_event(user, 'Update', slot, before={'status': before}, after={'status': slot.status})
        return changes


def percentages(obtained, maximum):
    numerator = np.array(list(obtained), dtype=object)
    denominator = np.array([Decimal(int(value)) for value in maximum], dtype=object)
    ratios = np.divide(numerator, denominator, out=np.full(len(numerator), ZERO, dtype=object), where=denominator != 0)
    return [(ratio * HUNDRED).quantize(CENT, rounding=ROUND_HALF_UP) for ratio in ratios]


def grade_for(percentage, bands):
    return next((band.grade for band in bands if band.min_percent <= percentage <= band.max_percent), '—')


def result_frame(exam):
    schedules = defaultdict(list)
    for row in schedule_values(exam):
        schedules[row['school_class_id']].append(row)
    slots = defaultdict(set)
    for class_id, subject_id, section_id in weekly_tests().filter(exam=exam).values_list(
        'school_class_id', 'subject_id', 'section_id',
    ):
        slots[class_id, subject_id].add(section_id)
    enrolled_marks = defaultdict(dict)
    placement = {}
    for row in mark_values(exam):
        key = row['enrollment_id']
        enrolled_marks[key][row['subject_id']] = row
        placement[key] = (row['enrollment__school_class_id'], row['enrollment__section_id'])

    rows = []
    for enrollment_id, marks in enrolled_marks.items():
        class_id, section_id = placement[enrollment_id]
        for subject in schedules[class_id]:
            subject_id = subject['subject_id']
            assigned_sections = slots.get((class_id, subject_id))
            if assigned_sections and section_id not in assigned_sections:
                continue
            mark = marks.get(subject_id)
            obtained = mark['obtained_marks'] if mark and mark['obtained_marks'] is not None else ZERO
            rows.append({
                'enrollment_id': enrollment_id, 'class_id': class_id, 'section_id': section_id,
                'obtained': obtained, 'maximum': subject['total_marks'],
                'failed': not mark or mark['is_absent'] or obtained < subject['pass_marks'],
            })
    if not rows:
        raise ExamError('Record at least one mark or absence for a scheduled subject before finalizing.')
    totals = pd.DataFrame(rows).groupby(['enrollment_id', 'class_id', 'section_id'], as_index=False).agg(
        total_obtained=('obtained', 'sum'), total_max=('maximum', 'sum'), failed=('failed', 'any'),
    )
    totals['percentage'] = percentages(totals['total_obtained'], totals['total_max'])
    totals['basis_points'] = totals['percentage'].map(lambda value: int(value * HUNDRED))
    totals['class_rank'] = totals.groupby('class_id')['basis_points'].rank(method='min', ascending=False).astype(int)
    totals['section_rank'] = totals.groupby('section_id')['basis_points'].rank(method='min', ascending=False).astype(int)
    return totals


def finalize_exam(exam, user):
    require_admin(user)
    with transaction.atomic():
        exam = exam_for_update(exam)
        totals = result_frame(exam)
        bands = list(grading_scales())
        fields = ('total_obtained', 'total_max', 'percentage', 'grade', 'class_rank', 'section_rank', 'result_status')
        results = [ExamResult(
            exam=exam, enrollment_id=row.enrollment_id, total_obtained=row.total_obtained,
            total_max=Decimal(int(row.total_max)), percentage=row.percentage, grade=grade_for(row.percentage, bands),
            class_rank=row.class_rank, section_rank=row.section_rank,
            result_status=ExamResult.Status.FAIL if row.failed else ExamResult.Status.PASS,
        ) for row in totals.itertuples(index=False)]
        ExamResult.objects.bulk_create(results, update_conflicts=True, unique_fields=['exam', 'enrollment'], update_fields=fields)
        exam.is_locked = True
        exam.save(update_fields=['is_locked'])
        record_event(user, 'Update', exam, before={'is_locked': False}, after={'is_locked': True, 'results': len(results)})
        return len(results)


def week_bounds(day):
    start = day - timedelta(days=day.weekday())
    return start, start + timedelta(days=6)


def weekly_leaderboard(filters):
    start, end = week_bounds(filters.get('week_start') or timezone.localdate())
    marks = list(leaderboard_values({**filters, 'week_start': start, 'week_end': end}))
    schedules = {(row['exam_id'], row['school_class_id'], row['subject_id']): row['total_marks']
                 for row in leaderboard_schedules({entry['exam_id'] for entry in marks})}
    rows = []
    for mark in marks:
        maximum = schedules.get((mark['exam_id'], mark['enrollment__school_class_id'], mark['subject_id']))
        if maximum:
            first, last = mark['enrollment__student__first_name'], mark['enrollment__student__last_name']
            rows.append({
                'enrollment_id': mark['enrollment_id'], 'name': f'{first} {last}'.strip(),
                'registration': mark['enrollment__student__registration_no'], 'attended': not mark['is_absent'],
                'marks': mark['obtained_marks'] or ZERO, 'maximum': maximum,
            })
    if not rows:
        return []
    totals = pd.DataFrame(rows).groupby(['enrollment_id', 'name', 'registration'], as_index=False).agg(
        obtained=('marks', 'sum'), maximum=('maximum', 'sum'), attended=('attended', 'any'),
    )
    totals = totals.loc[totals['attended']].copy()
    totals['percentage'] = percentages(totals['obtained'], totals['maximum'])
    totals['rank'] = totals['percentage'].map(lambda value: int(value * HUNDRED)).rank(method='min', ascending=False).astype(int)
    return totals.sort_values(['rank', 'registration', 'enrollment_id']).head(3).to_dict('records')


def working_days(start, end):
    excluded = holiday_dates(start, end)
    return [day for offset in range((end - start).days + 1)
            if (day := start + timedelta(days=offset)).weekday() != 6 and day not in excluded]


def audit_job(user, model, key, job, **details):
    AuditLog.objects.create(user=user, action='Update', table_name=model._meta.db_table, record_id=key.isoformat(),
                            new_value=json.dumps({'job': job, **details}))


def generate_weekly_tests(week=None, user=None, *, total_marks=20, pass_marks=8):
    if user is not None:
        require_admin(user)
    with transaction.atomic():
        lock_exam_jobs()
        start, end = week_bounds(week or timezone.localdate())
        if not 1 <= total_marks <= 9999 or not 0 <= pass_marks <= total_marks:
            raise ExamError('Weekly pass marks must fit the positive total.')
        year = current_year()
        if not year or end < year.start_date or start > year.end_date:
            raise ExamError('Select a week that overlaps the current academic year.')
        days = working_days(max(start, year.start_date), min(end, year.end_date))
        assigned = list(weekly_assignments(year, days[0], days[-1])) if days else []
        count = 0
        if assigned:
            name = f'Weekly Tests · {start:%d %b %Y}'
            linked = weekly_tests().filter(academic_year=year, week_start=start, exam__isnull=False)
            exam = Exam.objects.select_for_update().filter(pk__in=linked.values('exam_id')).first()
            if not exam:
                exam = Exam.objects.select_for_update().filter(academic_year=year, exam_type=Exam.Type.WEEKLY, name=name).first()
            if not exam:
                exam = Exam.objects.create(academic_year=year, exam_type=Exam.Type.WEEKLY, name=name,
                                           start_date=days[0], end_date=days[-1])
                record_event(user, 'Create', exam, after=snapshot(exam, EXAM_FIELDS))
            if not exam.is_locked:
                for assignment in assigned:
                    ExamSubject.objects.get_or_create(
                        exam=exam, school_class=assignment.school_class, subject=assignment.subject,
                        defaults={'total_marks': total_marks, 'pass_marks': pass_marks, 'exam_date': exam.end_date},
                    )
                    _, new = WeeklyTest.objects.get_or_create(
                        staff=assignment.staff, school_class=assignment.school_class, section=assignment.section,
                        subject=assignment.subject, week_start=start,
                        defaults={'academic_year': year, 'due_date': exam.end_date, 'exam': exam},
                    )
                    count += int(new)
        audit_job(user, WeeklyTest, start, 'generate_weekly_tests', created=count)
        return count


def mark_missed_weekly_tests(today=None, user=None):
    if user is not None:
        require_admin(user)
    with transaction.atomic():
        lock_exam_jobs()
        day = today or timezone.localdate()
        count = WeeklyTest.objects.filter(status=WeeklyTest.Status.DUE, due_date__lt=day).update(status=WeeklyTest.Status.MISSED)
        audit_job(user, WeeklyTest, day, 'mark_missed_weekly_tests', updated=count)
        return count


def calculate_teacher_rankings(month, user=None, *, today=None):
    if user is not None:
        require_admin(user)
    with transaction.atomic():
        lock_exam_jobs()
        start = month.replace(day=1)
        end = min(month.replace(day=monthrange(month.year, month.month)[1]), today or timezone.localdate())
        if end < start:
            raise ExamError('Select the current month or an earlier month.', 'month')
        staff = list(teachers_for_month(start, end))
        ids = [teacher.pk for teacher in staff]
        days = working_days(start, end)
        hours, tests = attendance_totals(ids, days), weekly_test_totals(ids, start, end)
        daily_hours = expected_daily_hours()
        rows = []
        for teacher in staff:
            eligible_days = sum(teacher.join_date <= day and (teacher.leave_date is None or day <= teacher.leave_date) for day in days)
            worked, present = hours.get(teacher.pk, {}).get('hours', ZERO), hours.get(teacher.pk, {}).get('days', 0)
            due, done = tests.get(teacher.pk, {}).get('due', 0), tests.get(teacher.pk, {}).get('done', 0)
            target = daily_hours * eligible_days
            components = []
            if target:
                components.append(min(HUNDRED, worked * HUNDRED / target))
            if due:
                components.append(Decimal(done) * HUNDRED / Decimal(due))
            score = (sum(components, ZERO) / Decimal(len(components))).quantize(CENT, rounding=ROUND_HALF_UP) if components else ZERO
            rows.append({'staff_id': teacher.pk, 'hours_worked': worked, 'present_days': present,
                         'tests_due': due, 'tests_done': done, 'score': score})
        if rows:
            ranked = pd.DataFrame(rows)
            ranked['rank'] = ranked['score'].map(lambda value: int(value * HUNDRED)).rank(method='min', ascending=False).astype(int)
            TeacherRanking.objects.bulk_create(
                [TeacherRanking(month=start, **entry) for entry in ranked.to_dict('records')], update_conflicts=True,
                unique_fields=['staff', 'month'],
                update_fields=['hours_worked', 'present_days', 'tests_due', 'tests_done', 'score', 'rank'],
            )
        TeacherRanking.objects.filter(month=start).exclude(staff_id__in=ids).delete()
        audit_job(user, TeacherRanking, start, 'calculate_teacher_rankings', teachers=len(rows))
        return len(rows)


def seed_grading_scales():
    with transaction.atomic():
        lock_exam_jobs()
        if grading_scales().exists():
            return 0
        for lower, upper, grade, remarks in DEFAULT_GRADES:
            record = GradingScale.objects.create(min_percent=Decimal(lower), max_percent=Decimal(upper), grade=grade, remarks=remarks)
            record_event(None, 'Create', record, after={'grade': grade, 'min_percent': lower, 'max_percent': upper})
        return len(DEFAULT_GRADES)
