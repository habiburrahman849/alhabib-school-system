from django.core.exceptions import ValidationError
from django.db import IntegrityError, connection, transaction

from accounts.audit import record_event, snapshot

from .models import Period, Timetable


PERIOD_FIELDS = ('period_no', 'start_time', 'end_time', 'is_break')
TIMETABLE_FIELDS = ('academic_year_id', 'school_class_id', 'section_id', 'subject_id',
                    'staff_id', 'period_id', 'day_of_week')


class TeacherClashError(ValidationError):
    pass


class ClassClashError(ValidationError):
    pass


def _lock_timetable():
    if connection.vendor == 'postgresql':
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(%s, %s)', [41268, 7])


@transaction.atomic
def save_period(*, actor, period_no, start_time, end_time, is_break=False):
    _lock_timetable()
    period = Period.objects.select_for_update().filter(pk=period_no).first()
    before = snapshot(period, PERIOD_FIELDS) if period else None
    if period is None:
        period = Period(period_no=period_no)
    period.start_time = start_time
    period.end_time = end_time
    period.is_break = is_break
    period.full_clean()
    if is_break and Timetable.objects.filter(period=period).exists():
        raise ValidationError({'is_break': 'An assigned period cannot be changed to a break.'})
    period.save()
    after = snapshot(period, PERIOD_FIELDS)
    if before != after:
        record_event(actor, 'Create' if before is None else 'Update', period, before=before, after=after)
    return period


def _check_clashes(slot):
    slots = Timetable.objects.filter(academic_year_id=slot.academic_year_id,
                                     day_of_week=slot.day_of_week, period_id=slot.period_id)
    if slot.pk:
        slots = slots.exclude(pk=slot.pk)
    if slots.filter(staff_id=slot.staff_id).exists():
        raise TeacherClashError('The teacher already has a class in this period.')
    if slots.filter(school_class_id=slot.school_class_id, section_id=slot.section_id).exists():
        raise ClassClashError('The class already has a lesson in this period.')


@transaction.atomic
def assign_slot(*, actor, academic_year, school_class, section, subject, staff, period, day_of_week, slot=None):
    _lock_timetable()
    if slot is not None:
        slot = Timetable.objects.select_for_update().get(pk=slot.pk)
    before = snapshot(slot, TIMETABLE_FIELDS) if slot else None
    if slot is None:
        slot = Timetable()
    slot.academic_year = academic_year
    slot.school_class = school_class
    slot.section = section
    slot.subject = subject
    slot.staff = staff
    slot.period = period
    slot.day_of_week = day_of_week
    slot.full_clean(validate_unique=False)
    locked_period = Period.objects.select_for_update().get(pk=slot.period_id)
    if locked_period.is_break:
        raise ValidationError({'period': 'A break period cannot have a lesson.'})
    if section.school_class_id != school_class.pk:
        raise ValidationError({'section': 'The section must belong to the selected class.'})
    _check_clashes(slot)
    try:
        with transaction.atomic():
            slot.save()
    except IntegrityError:
        _check_clashes(slot)
        raise
    after = snapshot(slot, TIMETABLE_FIELDS)
    if before != after:
        record_event(actor, 'Create' if before is None else 'Update', slot, before=before, after=after)
    return slot


@transaction.atomic
def remove_slot(*, actor, slot):
    _lock_timetable()
    slot = Timetable.objects.select_for_update().get(pk=slot.pk)
    record_event(actor, 'Delete', slot, before=snapshot(slot, TIMETABLE_FIELDS))
    slot.delete()