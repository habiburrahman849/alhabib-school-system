from calendar import monthrange
from datetime import date, time, timedelta
from decimal import Decimal, InvalidOperation

from django.contrib.auth.models import User
from django.db.models import Count, Q, Sum
from django.utils import timezone

from accounts.models import SystemSettings
from staff.models import Staff
from staff.selectors import assignment_records, staff_records, teacher_staff

from .models import Holiday, StaffAttendance


def attendance_records():
    return StaffAttendance.objects.select_related('staff', 'manual_edited_by')


def holidays():
    return Holiday.objects.all()


def is_working_day(day):
    return day.weekday() != 6 and not holidays().filter(holiday_date=day).exists()


def eligible_staff(day):
    return staff_records().filter(join_date__lte=day).filter(
        Q(leave_date__gte=day) | Q(leave_date__isnull=True, is_active=True),
    )


def eligible_admin_accounts():
    return User.objects.filter(is_active=True).filter(
        Q(profile__role='Admin') | Q(profile__isnull=True, is_superuser=True),
    ).order_by('pk')


def missing_teachers(day):
    return eligible_staff(day).filter(staff_type=Staff.Type.TEACHER, is_active=True).exclude(
        pk__in=StaffAttendance.objects.filter(attendance_date=day).values('staff_id'),
    )


def attendance_board(day, selected_staff=None):
    entries = attendance_records().filter(attendance_date=day)
    records = Staff.objects.filter(Q(pk__in=eligible_staff(day).values('pk')) | Q(pk__in=entries.values('staff_id')))
    if selected_staff is not None:
        records = records.filter(pk=selected_staff.pk)
        entries = entries.filter(staff=selected_staff)
    by_staff = {entry.staff_id: entry for entry in entries}
    return [(staff, by_staff.get(staff.pk)) for staff in records]


def late_cutoff():
    raw = SystemSettings.objects.filter(pk='LateAfterTime').values_list('setting_value', flat=True).first()
    try:
        cutoff = time.fromisoformat(raw or '09:00')
        return cutoff if cutoff.tzinfo is None else time(9)
    except ValueError:
        return time(9)


def expected_daily_hours():
    raw = SystemSettings.objects.filter(pk='ExpectedDailyHours').values_list('setting_value', flat=True).first()
    try:
        value = Decimal(raw or '6')
        if value.is_finite() and Decimal('0') <= value <= Decimal('24'):
            return value
    except InvalidOperation:
        pass
    return Decimal('6')


def monthly_ranking(day):
    start = day.replace(day=1)
    month_length = monthrange(day.year, day.month)[1]
    end = date(day.year, day.month, month_length)
    holiday_dates = set(holidays().filter(holiday_date__range=(start, end)).values_list('holiday_date', flat=True))
    working_days = [
        today for offset in range(month_length)
        if (today := start + timedelta(days=offset)).weekday() != 6 and today not in holiday_dates
    ]
    ranked = StaffAttendance.objects.filter(
        attendance_date__in=working_days, status__in=[StaffAttendance.Status.PRESENT, StaffAttendance.Status.LATE],
    ).values('staff_id', 'staff__full_name').annotate(
        hours=Sum('hours_worked', default=Decimal('0.00')), present_days=Count('pk'),
    ).order_by('-hours', '-present_days', 'staff__full_name', 'staff_id')
    rows, previous, rank = [], None, 0
    for index, entry in enumerate(ranked, start=1):
        score = (entry['hours'], entry['present_days'])
        if score != previous:
            rank, previous = index, score
        rows.append({**entry, 'rank': rank, 'hours': entry['hours'].quantize(Decimal('0.01'))})
    return rows, len(working_days), expected_daily_hours() * len(working_days)


def teacher_attendance_context(user):
    day = timezone.localdate()
    staff = teacher_staff(user)
    records = attendance_records().filter(staff=staff) if staff else StaffAttendance.objects.none()
    return {
        'teacher_record': staff, 'today_attendance': records.filter(attendance_date=day).first(),
        'teacher_history': records, 'teacher_assignments': assignment_records(staff=staff) if staff else [],
        'attendance_today': day,
        'can_use_clock': bool(staff and staff.is_active and staff.join_date <= day
                              and (staff.leave_date is None or staff.leave_date >= day)),
    }
