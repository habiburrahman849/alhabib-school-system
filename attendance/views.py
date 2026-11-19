from datetime import date

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.access import admin_required, teacher_required
from staff.exceptions import StaffRuleError
from staff.selectors import staff_records, teacher_staff
from staff.views import phase3_context, render_form

from .forms import AttendanceCorrectionForm, AttendanceFilter, HolidayForm
from .models import StaffAttendance
from .selectors import attendance_board, attendance_records, holidays, is_working_day, monthly_ranking, teacher_attendance_context
from .services import admin_correct_attendance, check_in, check_out, save_holiday


@admin_required
def board(request):
    today = timezone.localdate()
    filters = AttendanceFilter(request.GET or None, initial={'date': today})
    data = filters.cleaned_data if filters.is_valid() else {}
    selected_date = data.get('date') or today
    rows = attendance_board(selected_date, data.get('staff'))
    return render(request, 'attendance/board.html', {
        **phase3_context('Attendance Board', 'attendance:board'),
        'filters': filters, 'day': selected_date, 'working_day': is_working_day(selected_date),
        'page': Paginator(rows, 25).get_page(request.GET.get('page')),
    })


@admin_required
def ranking(request):
    try:
        month = date.fromisoformat(f"{request.GET.get('month', '')}-01")
    except ValueError:
        month = timezone.localdate().replace(day=1)
    rows, days, expected = monthly_ranking(month)
    return render(request, 'attendance/ranking.html', {
        **phase3_context('Monthly Hours Ranking', 'attendance:ranking'),
        'month': month, 'rows': rows, 'working_days': days, 'expected_hours': expected,
    })


@admin_required
def correct(request, pk, day):
    try:
        selected_date = date.fromisoformat(day)
    except ValueError as error:
        raise Http404 from error
    staff = get_object_or_404(staff_records(), pk=pk)
    entry = attendance_records().filter(staff=staff, attendance_date=selected_date).first()
    entry = entry or StaffAttendance(staff=staff, attendance_date=selected_date, status=StaffAttendance.Status.ABSENT)
    form = AttendanceCorrectionForm(request.POST if request.method == 'POST' else None, initial={
        'check_in': entry.check_in_time, 'check_out': entry.check_out_time, 'status': entry.status,
    })
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        try:
            admin_correct_attendance(entry, data['check_in'], data['check_out'], data['status'], request.user, data['reason'])
        except StaffRuleError as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, 'Attendance correction saved.')
            return redirect(f"{reverse('attendance:board')}?date={selected_date.isoformat()}")
    return render_form(request, form, 'Manual Attendance Correction', f"{reverse('attendance:board')}?date={day}",
                       'attendance:board', description=f'{staff.full_name} · {selected_date:%d %b %Y} · Asia/Karachi')


@admin_required
def holiday_list(request):
    return render(request, 'attendance/holidays.html', {
        **phase3_context('Holidays', 'attendance:holidays'),
        'page': Paginator(holidays(), 25).get_page(request.GET.get('page')),
    })


@admin_required
def add_holiday(request):
    form = HolidayForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            save_holiday(form, request.user)
        except StaffRuleError as error:
            form.add_error('holiday_date', str(error))
        else:
            messages.success(request, 'Holiday saved.')
            return redirect('attendance:holidays')
    return render_form(request, form, 'Add holiday', reverse('attendance:holidays'), 'attendance:holidays')


@teacher_required
def mine(request):
    context = teacher_attendance_context(request.user)
    context['page'] = Paginator(context['teacher_history'], 20).get_page(request.GET.get('page'))
    return render(request, 'attendance/mine.html', {**context, 'page_title': 'My Attendance'})


def clock_action(request, action, success):
    try:
        action(teacher_staff(request.user), request.user)
    except StaffRuleError as error:
        messages.error(request, str(error))
    else:
        messages.success(request, success)
    return redirect('accounts:teacher_dashboard' if request.POST.get('return_to') == 'dashboard' else 'attendance:mine')


@teacher_required
@require_POST
def clock_in(request):
    return clock_action(request, check_in, 'Check-in recorded.')


@teacher_required
@require_POST
def clock_out(request):
    return clock_action(request, check_out, 'Check-out recorded.')
