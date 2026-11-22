from datetime import time

from django.db.models import Avg, Count, Q, Sum
from django.utils import timezone

from academics.models import Timetable
from attendance.models import StaffAttendance
from attendance.selectors import eligible_staff, is_working_day
from documents.models import DisciplineCase
from exams.models import Exam, ExamResult, TeacherRanking, WeeklyTest
from exams.selectors import assigned_schedules, marks_for_schedule, scheduled_sections, student_roster
from fees.models import ReceiptItem, StudentFee
from fees.selectors import outstanding_invoices, receipts
from finance.money import ZERO
from finance.models import SalaryPayment
from finance.selectors import expenses, ledger_summary
from staff.models import Staff
from staff.selectors import assignment_records
from students.models import Student


def principal_dashboard_data(year):
    today = timezone.localdate()
    exams = Exam.objects.filter(academic_year=year, is_active=True, end_date__gte=today) if year else Exam.objects.none()
    eligible = eligible_staff(today)
    attendance = StaffAttendance.objects.filter(attendance_date=today, staff__in=eligible)
    counts = attendance.aggregate(
        present=Count('pk', filter=Q(status__in=[StaffAttendance.Status.PRESENT, StaffAttendance.Status.LATE])),
        late=Count('pk', filter=Q(status=StaffAttendance.Status.LATE)),
        absent=Count('pk', filter=Q(status=StaffAttendance.Status.ABSENT)),
    )
    alert_enabled = timezone.localtime().time() >= time(9) and is_working_day(today)
    cases = DisciplineCase.objects.filter(status=DisciplineCase.Status.PROPOSED)
    trend = ExamResult.objects.filter(exam__academic_year=year, exam__is_locked=True) if year else ExamResult.objects.none()
    return {'upcoming_exams': exams.order_by('start_date', 'pk')[:5],
            'active_students': Student.objects.filter(status=Student.Status.ACTIVE).count(),
            'active_staff': Staff.objects.filter(status=Staff.Status.ACTIVE, is_active=True).count(),
            'attendance_counts': counts, 'attendance_total': eligible.count(), 'alert_enabled': alert_enabled,
            'missing_teachers': eligible.filter(staff_type=Staff.Type.TEACHER, is_active=True).filter(
                Q(attendance_records__attendance_date=today, attendance_records__status=StaffAttendance.Status.ABSENT)
                | ~Q(pk__in=attendance.values('staff_id'))).distinct() if alert_enabled else Staff.objects.none(),
            'proposed_count': cases.count(), 'proposed_cases': cases.select_related('enrollment__student')[:5],
            'performance_trend': trend.order_by().values('exam_id', 'exam__name', 'exam__end_date', 'enrollment__school_class__class_name')
            .annotate(average=Avg('percentage'), students=Count('pk')).order_by('-exam__end_date', 'enrollment__school_class__class_name')[:20]}


def accountant_dashboard_data():
    today = timezone.localdate()
    month = today.replace(day=1)
    outstanding = outstanding_invoices(today=today)
    overdue = outstanding.filter(due_date__lt=today)
    collected = receipts().filter(is_cancelled=False, receipt_date__range=(month, today))
    paid = SalaryPayment.objects.filter(month=month, is_cancelled=False, status=SalaryPayment.Status.PAID)
    return {
        'outstanding_total': outstanding.aggregate(total=Sum('balance', default=ZERO))['total'],
        'overdue_invoices': overdue[:5],
        'overdue_count': overdue.order_by().values('enrollment__student_id').distinct().count(),
        'overdue_total': overdue.aggregate(total=Sum('balance', default=ZERO))['total'],
        'monthly_billed': StudentFee.objects.filter(month_year=month, is_cancelled=False).aggregate(total=Sum('net_amount', default=ZERO))['total'],
        'monthly_invoice_paid': ReceiptItem.objects.filter(student_fee__month_year=month, student_fee__is_cancelled=False,
                                                          receipt__is_cancelled=False, receipt__receipt_date__lte=today)
        .aggregate(total=Sum('amount_paid', default=ZERO))['total'],
        'monthly_collected': collected.aggregate(total=Sum('total_amount', default=ZERO))['total'],
        'today_collected': collected.filter(receipt_date=today).aggregate(total=Sum('total_amount', default=ZERO))['total'],
        'payroll_paid': paid.count(),
        'payroll_total': Staff.objects.filter(status=Staff.Status.ACTIVE, is_active=True, join_date__lte=today)
        .filter(Q(leave_date__isnull=True) | Q(leave_date__gte=today)).count(),
        'bank_balances': ledger_summary()['banks'],
        'recent_receipts': receipts().filter(is_cancelled=False, receipt_date__lte=today)[:5],
        'recent_expenses': expenses().filter(is_cancelled=False, expense_date__lte=today)[:5],
    }


def teacher_dashboard_data(staff, year):
    today = timezone.localdate()
    tests = WeeklyTest.objects.filter(staff=staff, academic_year=year) if staff and year else WeeklyTest.objects.none()
    assignments = assignment_records(staff=staff, year=year) if staff and year else []
    timetable = Timetable.objects.filter(staff=staff, academic_year=year, day_of_week=today.weekday()) if staff and year else Timetable.objects.none()
    pending = 0
    if staff and year:
        for schedule in assigned_schedules(staff).filter(exam__academic_year=year, exam__is_locked=False, exam_date__lte=today):
            for section in scheduled_sections(schedule, staff):
                roster = student_roster(schedule.exam, schedule.school_class, section)
                pending += roster.exclude(pk__in=marks_for_schedule(schedule, section).values('enrollment_id')).count()
    result_sections = assignments.values('section_id') if staff and year else []
    results = ExamResult.objects.filter(exam__academic_year=year, exam__is_locked=True,
                                        enrollment__section_id__in=result_sections, section_rank__lte=3) if staff and year else ExamResult.objects.none()
    return {
        'assignment_count': assignments.count() if staff and year else 0,
        'tests_due': tests.filter(status=WeeklyTest.Status.DUE).count(),
        'marks_pending': pending,
        'teacher_rank': TeacherRanking.objects.filter(staff=staff, month=today.replace(day=1)).first() if staff else None,
        'today_timetable': timetable.select_related('period', 'school_class', 'section', 'subject').order_by('period__start_time', 'pk'),
        'class_leaders': results.select_related('exam', 'enrollment__student', 'enrollment__school_class', 'enrollment__section').order_by('-exam__end_date', 'enrollment__section_id', 'section_rank', 'pk')[:30],
        'weekly_tests': tests.select_related('school_class', 'section', 'subject').order_by('-week_start', 'due_date', 'pk')[:5],
    }