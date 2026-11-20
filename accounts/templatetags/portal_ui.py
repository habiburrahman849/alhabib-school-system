from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django import template
from django.db.models import Count, Q, Sum
from django.urls import reverse
from django.utils import timezone

from academics.models import AcademicYear
from accounts.access import school_role
from attendance.models import StaffAttendance
from attendance.selectors import attendance_records, eligible_staff
from documents.selectors import discipline_cases
from fees.selectors import outstanding_invoices, receipts
from finance.models import CashTransaction
from finance.money import ZERO
from finance.selectors import expenses, ledger_entries, ledger_summary
from staff.selectors import staff_records
from students.models import Student, StudentEnrollment

register = template.Library()

NAV_GROUPS = (
    ('Overview', ('Dashboards', 'My Dashboard')),
    ('People', ('Students', 'Staff & Attendance', 'Attendance', 'Discipline')),
    ('Academics', ('Academics', 'Weekly Tests & Marks')),
    ('Finance & Exams', ('Fees & Finance', 'Exams & Documents')),
    ('System', ('System & Security', 'Notifications')),
)
TONES = {'dashboard': 'blue', 'users': 'cyan', 'book': 'purple', 'clock': 'green',
         'wallet': 'amber', 'file': 'coral', 'shield': 'purple', 'bell': 'amber'}
TAB_ICONS = (
    ('attendance', 'clock'), ('ranking', 'chart'), ('principal', 'school'), ('accountant', 'wallet'),
    ('invoices', 'file'), ('receipt', 'wallet'), ('fee', 'wallet'), ('cash', 'wallet'),
    ('payroll', 'wallet'), ('expenses', 'wallet'), ('teacher', 'users'), ('staff', 'users'),
    ('enroll', 'clipboard'), ('guardian', 'users'), ('siblings', 'users'), ('admission', 'users'),
    ('directory', 'users'), ('roster', 'chart'), ('strength', 'chart'), ('settings', 'settings'),
    ('audit', 'clipboard'), ('results', 'chart'), ('marks', 'clipboard'), ('tests', 'clipboard'),
    ('grades', 'book'), ('grading', 'book'), ('documents', 'file'), ('log', 'clipboard'),
)
ADMIN_ACTIONS = (
    ('Admit Student', 'students:admit', 'plus', 'blue'),
    ('Student Directory', 'students:directory', 'users', 'cyan'),
    ('Staff Attendance', 'attendance:board', 'clock', 'purple'),
    ('Collect Fee', 'fees:collect', 'wallet', 'green'),
    ('Monthly Invoices', 'fees:monthly', 'file', 'amber'),
    ('Issue Documents', 'documents:index', 'clipboard', 'coral'),
)
TEACHER_ACTIONS = (
    ('Check In / Out', 'attendance:mine', 'clock', 'green'),
    ('My Classes', 'staff:my_assignments', 'book', 'blue'),
    ('Weekly Tests', 'exams:my_weekly', 'clipboard', 'purple'),
    ('Marks Entry', 'exams:my_marks', 'pencil', 'amber'),
)


@register.filter
def initials(value):
    parts = str(value or '').strip().split()
    if len(parts) > 1:
        return (parts[0][0] + parts[-1][0]).upper()
    return parts[0][:2].upper() if parts else '—'


@register.filter
def tab_icon(label):
    return next((icon for word, icon in TAB_ICONS if word in label.lower()), 'grid')


@register.simple_tag
def navigation_sections(entries):
    entries = list(entries or [])
    groups = []
    for heading, labels in NAV_GROUPS:
        items = [(label, icon, links, grouped, active, TONES.get(icon, 'blue'))
                 for label, icon, links, grouped, active in entries if label in labels]
        if items:
            groups.append((heading, items))
    extra = [(label, icon, links, grouped, active, TONES.get(icon, 'blue'))
             for label, icon, links, grouped, active in entries if not any(label in names for _, names in NAV_GROUPS)]
    if extra:
        groups.append(('More', extra))
    return groups


def count_status(queryset):
    return {row['status']: row['total'] for row in queryset.order_by().values('status').annotate(total=Count('pk'))}


@register.simple_tag
def student_directory_counts(user):
    role = school_role(user) if user.is_authenticated else ''
    if role not in {'Admin', 'Teacher'}:
        return {}
    data = count_status(Student.objects.exclude(status=Student.Status.DRAFT))
    if role == 'Admin':
        data['Draft'] = Student.objects.filter(status=Student.Status.DRAFT, admission_draft__discarded=False).count()
    data['all'] = sum(value for status, value in data.items() if status != 'Draft')
    return data


@register.simple_tag
def staff_directory_counts(user):
    if not user.is_authenticated or school_role(user) != 'Admin':
        return {}
    data = count_status(staff_records())
    data['Draft'] = staff_records(state='Draft').count()
    data['all'] = sum(value for status, value in data.items() if status != 'Draft')
    return data


@register.simple_tag
def dues_status_counters(user):
    if not user.is_authenticated or school_role(user) != 'Admin':
        return []
    today = timezone.localdate()
    statuses = [(status, status, outstanding_invoices(today=today, status=status).count())
                for status in ('Overdue', 'Partial', 'Pending')]
    return [('All outstanding', '', sum(item[2] for item in statuses)), *statuses]


@register.simple_tag
def discipline_status_counters(user):
    if not user.is_authenticated or school_role(user) != 'Admin':
        return []
    data = count_status(discipline_cases())
    return [('All cases', '', sum(data.values())), *((name, name, data.get(name, 0))
            for name in ('Proposed', 'Verified', 'Rejected', 'Resolved'))]


def percentage(part, total):
    if not total:
        return 0
    return min(100, max(0, int((Decimal(part) * 100 / Decimal(total)).quantize(Decimal('1'), rounding=ROUND_HALF_UP))))


def by_day(records, field, start, end, amount):
    return {row[field]: row['amount'] for row in records.filter(**{f'{field}__range': (start, end)}).order_by().values(
        field,
    ).annotate(amount=Sum(amount, default=ZERO))}


def sparkline(values):
    low, high = min(values), max(values)
    return ' '.join(
        f'{index * 18 + 1},{int(29 - 24 * (value - low) / (high - low)) if high != low else 17}'
        for index, value in enumerate(values)
    )


def balance_line(balance, changes):
    current = balance - sum(changes, ZERO)
    result = []
    for value in changes:
        current += value
        result.append(current)
    return sparkline(result)


def money(amount):
    return f'PKR {amount:,.2f}'


def finance_cards(today):
    month = today.replace(day=1)
    days = [today - timedelta(days=offset) for offset in range(6, -1, -1)]
    start = min(month, days[0])
    income = by_day(receipts().filter(is_cancelled=False), 'receipt_date', start, today, 'total_amount')
    spending = by_day(expenses().filter(is_cancelled=False), 'expense_date', start, today, 'amount')
    ledger = ledger_entries().filter(txn_date__range=(start, today)).order_by().values('txn_date', 'mode').annotate(
        incoming=Sum('amount', filter=Q(direction=CashTransaction.Direction.IN), default=ZERO),
        outgoing=Sum('amount', filter=Q(direction=CashTransaction.Direction.OUT), default=ZERO),
    )
    movements = {(row['txn_date'], row['mode']): row['incoming'] - row['outgoing'] for row in ledger}
    summary = ledger_summary()
    cash = summary['cash_in_hand']
    bank = sum((account.balance for account in summary['banks']), ZERO)
    income_month = sum((value for day, value in income.items() if day >= month), ZERO)
    expense_month = sum((value for day, value in spending.items() if day >= month), ZERO)
    net_month = sum((value for (day, _), value in movements.items() if day >= month), ZERO)
    cards = [
        {'tone': 'green', 'label': 'Income Today', 'amount': money(income.get(today, ZERO)), 'detail': 'This month',
         'period_amount': money(income_month), 'icon': 'trend', 'line': sparkline([income.get(day, ZERO) for day in days])},
        {'tone': 'coral', 'label': 'Expenses Today', 'amount': money(spending.get(today, ZERO)), 'detail': 'This month',
         'period_amount': money(expense_month), 'icon': 'arrow-down', 'line': sparkline([spending.get(day, ZERO) for day in days])},
        {'tone': 'blue', 'label': 'Cash in Hand', 'amount': money(cash), 'detail': 'Current cash balance',
         'icon': 'wallet', 'line': balance_line(cash, [movements.get((day, CashTransaction.Mode.CASH), ZERO) for day in days])},
        {'tone': 'purple', 'label': 'Bank Balance', 'amount': money(bank), 'detail': 'Net movement this month',
         'period_amount': money(net_month), 'icon': 'bank',
         'line': balance_line(bank, [movements.get((day, CashTransaction.Mode.BANK), ZERO) for day in days])},
    ]
    activity = [(day, money(income.get(day, ZERO)), money(spending.get(day, ZERO))) for day in reversed(days)]
    return cards, activity, income.get(today, ZERO), income_month


def operations_cards(today, year, collected, monthly_collection):
    admitted = Student.objects.exclude(status=Student.Status.DRAFT)
    active = admitted.filter(status=Student.Status.ACTIVE)
    active_count = active.count()
    enrolled = StudentEnrollment.objects.filter(academic_year=year, student__status=Student.Status.ACTIVE).count() if year else 0
    eligible = eligible_staff(today).order_by().values('pk')
    attendance = attendance_records().filter(attendance_date=today, staff_id__in=eligible).aggregate(
        present=Count('pk', filter=Q(status__in=(StaffAttendance.Status.PRESENT, StaffAttendance.Status.LATE))),
        late=Count('pk', filter=Q(status=StaffAttendance.Status.LATE)),
    )
    expected = eligible.count()
    unpaid = outstanding_invoices(today=today)
    debt = unpaid.aggregate(value=Sum('balance', default=ZERO), people=Count('enrollment__student_id', distinct=True))
    return [
        {'tone': 'blue', 'label': 'Active Students', 'value': active_count, 'detail': f'{enrolled} enrolled this session',
         'percent': percentage(enrolled, active_count), 'icon': 'users'},
        {'tone': 'green', 'label': 'Staff Present Today', 'value': f'{attendance["present"]} / {expected}',
         'detail': f'{attendance["late"]} late', 'percent': percentage(attendance['present'], expected), 'icon': 'clock'},
        {'tone': 'purple', 'label': 'Collected Today', 'value': money(collected), 'detail': 'Of this month’s receipts',
         'percent': percentage(collected, monthly_collection), 'icon': 'wallet', 'private': True},
        {'tone': 'amber', 'label': 'Unpaid Fees', 'value': debt['people'],
         'detail': money(debt['value']), 'percent': percentage(debt['people'], admitted.count()), 'icon': 'file', 'private_detail': True},
    ]


@register.simple_tag(takes_context=True)
def dashboard_display(context):
    user = context['request'].user
    role = school_role(user) if user.is_authenticated else ''
    now = timezone.localtime()
    year = AcademicYear.objects.filter(is_current=True).first()
    teacher = context.get('teacher_record')
    name = (teacher.full_name if teacher else user.get_full_name() or user.get_username()) if role == 'Teacher' else ''
    actions = ADMIN_ACTIONS if role == 'Admin' else TEACHER_ACTIONS if role == 'Teacher' else ()
    display = {
        'session': year.year_name if year else '', 'now': now, 'name': name,
        'actions': [(label, reverse(route), icon, tone) for label, route, icon, tone in actions],
    }
    if role == 'Admin':
        cards, activity, total, month_total = finance_cards(now.date())
        display.update(finance=cards, activity=activity, operations=operations_cards(now.date(), year, total, month_total))
    return display
