from datetime import datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.db import transaction
from django.utils import timezone

from academics.models import AcademicYear, Section, Subject
from accounts.access import school_role
from accounts.audit import record_event, snapshot
from accounts.models import Notification, SystemSettings
from staff.exceptions import PermissionDeniedError, StaffRuleError
from staff.models import Staff, TeacherAssignment
from staff.services import require_admin

from .exceptions import AlreadyCheckedIn, AlreadyCheckedOut, NotCheckedIn
from .models import AttendanceJobRun, Holiday, StaffAttendance
from .selectors import eligible_admin_accounts, is_working_day, late_cutoff, missing_teachers


ATTENDANCE_FIELDS = ('check_in_time', 'check_out_time', 'hours_worked', 'status', 'source',
                     'manual_edited_by_id', 'remarks')
MISSING_CHECKOUT = 'no check-out'


def worked_hours(start, end):
    if start is None or end is None:
        return None
    delta = end - start
    seconds = Decimal(delta.days * 86400 + delta.seconds) + Decimal(delta.microseconds).scaleb(-6)
    return (seconds / Decimal(3600)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def teacher_clock_staff(staff, user, day):
    if staff is None or not user.is_authenticated or not user.is_active or school_role(user) != 'Teacher':
        raise PermissionDeniedError('Link an active teacher account before using the attendance clock.')
    locked = Staff.objects.select_for_update().get(pk=staff.pk)
    if (
        not locked.is_active or locked.staff_type != Staff.Type.TEACHER or locked.join_date > day
        or (locked.leave_date is not None and locked.leave_date < day)
        or not hasattr(locked, 'user_profile') or locked.user_profile.user_id != user.pk
    ):
        raise PermissionDeniedError('Only the linked active teacher can use this attendance clock.')
    return locked


def check_in(staff, user):
    with transaction.atomic():
        now = timezone.now()
        local = timezone.localtime(now)
        staff = teacher_clock_staff(staff, user, local.date())
        status = StaffAttendance.Status.LATE if local.time() > late_cutoff() else StaffAttendance.Status.PRESENT
        entry, created = StaffAttendance.objects.select_for_update().get_or_create(
            staff=staff, attendance_date=local.date(),
            defaults={'check_in_time': now, 'source': StaffAttendance.Source.BUTTON, 'status': status},
        )
        before = None
        if not created:
            if entry.check_in_time is not None:
                raise AlreadyCheckedIn('You already checked in today.')
            before = snapshot(entry, ATTENDANCE_FIELDS)
            entry.check_in_time, entry.source, entry.status = now, StaffAttendance.Source.BUTTON, status
            entry.save(update_fields=['check_in_time', 'source', 'status', 'updated_at'])
        record_event(user, 'Create' if created else 'Update', entry, before=before,
                     after=snapshot(entry, ATTENDANCE_FIELDS))
        return entry


def check_out(staff, user):
    with transaction.atomic():
        now = timezone.now()
        day = timezone.localtime(now).date()
        staff = teacher_clock_staff(staff, user, day)
        entry = StaffAttendance.objects.select_for_update().filter(staff=staff, attendance_date=day).first()
        if entry is None or entry.check_in_time is None:
            raise NotCheckedIn('Check in before checking out.')
        if entry.check_out_time is not None:
            raise AlreadyCheckedOut('You already checked out today.')
        if now < entry.check_in_time:
            raise StaffRuleError('The server clock is earlier than your check-in. Ask an admin to review it.')
        before = snapshot(entry, ATTENDANCE_FIELDS)
        entry.check_out_time = now
        entry.hours_worked = worked_hours(entry.check_in_time, now)
        entry.save(update_fields=['check_out_time', 'hours_worked', 'updated_at'])
        record_event(user, 'Update', entry, before=before, after=snapshot(entry, ATTENDANCE_FIELDS))
        return entry


def admin_correct_attendance(attendance_row, new_in, new_out, status, user, reason):
    require_admin(user)
    with transaction.atomic():
        reason = (reason or '').strip()
        if not reason:
            raise StaffRuleError('Enter a reason for the correction.')
        if status not in StaffAttendance.Status.values:
            raise StaffRuleError('Choose an attendance status.')
        day = attendance_row.attendance_date
        if day > timezone.localdate():
            raise StaffRuleError('Attendance cannot be recorded for a future day.')
        for timestamp in (new_in, new_out):
            if timestamp and (timezone.is_naive(timestamp) or timezone.localtime(timestamp).date() != day):
                raise StaffRuleError('Check-in and check-out must be local times on the attendance date.')
        if new_out and (new_in is None or new_out < new_in):
            raise StaffRuleError('Check-out requires a check-in and must be at or after it.')
        if status in {StaffAttendance.Status.ABSENT, StaffAttendance.Status.LEAVE} and (new_in or new_out):
            raise StaffRuleError('Clear both times for an absent or leave record.')
        staff = Staff.objects.select_for_update().get(pk=attendance_row.staff_id)
        if day < staff.join_date or (staff.leave_date and day > staff.leave_date):
            raise StaffRuleError('The date must be within the staff member’s employment period.')
        previous = StaffAttendance.objects.select_for_update().filter(staff=staff, attendance_date=day).first()
        entry = previous or StaffAttendance(staff=staff, attendance_date=day)
        before = snapshot(entry, ATTENDANCE_FIELDS) if previous else None
        entry.check_in_time, entry.check_out_time = new_in, new_out
        entry.status, entry.source, entry.manual_edited_by = status, StaffAttendance.Source.MANUAL, user
        entry.hours_worked = worked_hours(new_in, new_out)
        if new_out or not new_in:
            entry.remarks = '\n'.join(line for line in entry.remarks.splitlines() if line.strip() != MISSING_CHECKOUT)
        entry.save()
        record_event(user, 'Update' if previous else 'Create', entry, before=before,
                     after={**snapshot(entry, ATTENDANCE_FIELDS), 'reason': reason})
        return entry


def save_holiday(form, actor):
    require_admin(actor)
    with transaction.atomic():
        holiday, created = Holiday.objects.get_or_create(
            holiday_date=form.cleaned_data['holiday_date'], defaults={'title': form.cleaned_data['title']},
        )
        if not created:
            raise StaffRuleError('A holiday is already recorded for that date.')
        record_event(actor, 'Create', holiday, after=snapshot(holiday, ('holiday_date', 'title')))
        return holiday


def send_absent_alert():
    with transaction.atomic():
        day = timezone.localdate()
        run, created = AttendanceJobRun.objects.get_or_create(job='send_absent_alert', run_date=day)
        if not created:
            return 0
        working = is_working_day(day)
        names = list(missing_teachers(day).values_list('full_name', flat=True)) if working else []
        count = 0
        if names:
            for admin in eligible_admin_accounts():
                notice = Notification.objects.create(
                    to_user=admin, title=f'Teacher attendance · {day:%d %b %Y}',
                    message='Teachers without an attendance record:\n' + '\n'.join(names),
                )
                record_event(None, 'Create', notice, after={'to_user_id': admin.pk, 'run_id': run.pk})
                count += 1
        record_event(None, 'Create', run, after={'job': run.job, 'date': day, 'working_day': working,
                                                 'teachers': len(names), 'notifications': count})
        return count


def close_open_attendance():
    with transaction.atomic():
        day = timezone.localdate()
        run, created = AttendanceJobRun.objects.get_or_create(job='close_open_attendance', run_date=day)
        matching = StaffAttendance.objects.select_for_update().filter(
            attendance_date__lte=day, check_in_time__isnull=False, check_out_time__isnull=True,
        ).order_by('pk')
        count = 0
        for entry in matching:
            before = entry.remarks
            if MISSING_CHECKOUT in (line.strip() for line in before.splitlines()):
                continue
            entry.remarks = f'{before.rstrip()}\n{MISSING_CHECKOUT}'.lstrip()
            entry.save(update_fields=['remarks', 'updated_at'])
            record_event(None, 'Update', entry, before={'remarks': before}, after={'remarks': entry.remarks})
            count += 1
        if created or count:
            record_event(None, 'Create' if created else 'Update', run,
                         after={'job': run.job, 'date': day, 'marked': count})
        return count


def seed_phase3():
    with transaction.atomic():
        for key, value, description in (
            ('LateAfterTime', '09:00', 'Teacher check-in cutoff'),
            ('ExpectedDailyHours', '6', 'Expected daily staff hours'),
        ):
            setting, created = SystemSettings.objects.get_or_create(
                setting_key=key, defaults={'setting_value': value, 'description': description},
            )
            if created:
                record_event(None, 'Create', setting, after={'value': value})
        SystemSettings.objects.select_for_update().get(pk='LateAfterTime')
        year = AcademicYear.objects.filter(is_current=True).first()
        if year is None:
            raise StaffRuleError('Set a current academic year in Academics before seeding Phase 3.')
        section = Section.objects.filter(is_active=True, school_class__is_active=True).order_by('pk').first()
        if section is None:
            from academics.models import SchoolClass

            school_class = SchoolClass.objects.filter(is_active=True).first()
            if school_class is None:
                raise StaffRuleError('Create an active class in Academics before seeding Phase 3.')
            section, created = Section.objects.get_or_create(school_class=school_class, section_name='Phase 3 Demo')
            if created:
                record_event(None, 'Create', section)
        subject, created = Subject.objects.get_or_create(
            subject_code='PH3-DEMO', defaults={'subject_name': 'Phase Three Sample Subject'},
        )
        if created:
            record_event(None, 'Create', subject)
        totals = {'staff': 0, 'assignments': 0, 'attendance': 0}
        for index, (name, kind) in enumerate((
            ('Sample Teacher Amina', Staff.Type.TEACHER),
            ('Sample Teacher Bilal', Staff.Type.TEACHER),
            ('Sample Clerk Sara', Staff.Type.CLERK),
        ), start=1):
            staff, created = Staff.objects.get_or_create(cnic=f'00000-000000{index}-0', defaults={
                'full_name': name, 'staff_type': kind, 'join_date': timezone.localdate() - timedelta(days=7),
                'basic_salary': Decimal('0.00'), 'phone': f'0300000000{index}',
            })
            if created:
                totals['staff'] += 1
                record_event(None, 'Create', staff)
            if staff.staff_type != Staff.Type.TEACHER:
                continue
            assignment, created = TeacherAssignment.objects.get_or_create(
                staff=staff, academic_year=year, school_class=section.school_class, section=section, subject=subject,
            )
            if created:
                totals['assignments'] += 1
                record_event(None, 'Create', assignment)
            day = staff.join_date
            if day.weekday() == 6:
                day += timedelta(days=1)
            start = timezone.make_aware(datetime.combine(day, time(8, 45)))
            end = start + timedelta(hours=6)
            entry, created = StaffAttendance.objects.get_or_create(staff=staff, attendance_date=day, defaults={
                'check_in_time': start, 'check_out_time': end,
                'hours_worked': worked_hours(start, end), 'status': StaffAttendance.Status.PRESENT,
                'source': StaffAttendance.Source.MANUAL, 'remarks': 'Fictional sample attendance',
            })
            if created:
                totals['attendance'] += 1
                record_event(None, 'Create', entry)
        return totals
