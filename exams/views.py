from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from academics.models import Section
from accounts.access import admin_required, school_role, teacher_required
from staff.selectors import teacher_staff

from .exceptions import ExamAccessDenied, ExamError, ExamLocked
from .forms import (
    ExamForm, GradingForm, LeaderboardFilter, MarksForm, RankingMonthForm, ResultsFilter, ScheduleForm,
    WeekGenerationForm, WeeklyFilter,
)
from .selectors import (
    assigned_schedules, exams, grading_scales, marks_for_schedule, result_subjects, results, scheduled_sections,
    scheduled_subjects, student_roster, teacher_rankings, weekly_tests, with_mark_sheets,
)
from .services import (
    calculate_teacher_rankings, finalize_exam, generate_weekly_tests, mark_missed_weekly_tests,
    require_mark_access, save_exam, save_grade, save_marks, save_schedule, week_bounds, weekly_leaderboard,
)
from .ui import bind_error, context, page_for, render_form


@admin_required
@require_GET
def index(request):
    return render(request, 'exams/index.html', {
        **context('Exams & Schedule', 'exams:index'), 'page': page_for(request, exams()),
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def edit_exam(request, pk=None):
    exam = get_object_or_404(exams(), pk=pk) if pk is not None else None
    form = ExamForm(request.POST if request.method == 'POST' else None, instance=exam)
    if request.method == 'POST' and form.is_valid():
        try:
            saved = save_exam(request.user, form.cleaned_data, exam)
        except ExamError as error:
            bind_error(form, error)
        else:
            messages.success(request, 'Exam saved.')
            return redirect('exams:detail', pk=saved.pk)
    back = reverse('exams:detail', args=[pk]) if exam else reverse('exams:index')
    return render_form(request, 'Edit Exam' if exam else 'Add Exam', 'exams:index', form, back)


@admin_required
@require_GET
def detail(request, pk):
    exam = get_object_or_404(exams(), pk=pk)
    schedules = [(row, scheduled_sections(row)) for row in scheduled_subjects(exam)]
    return render(request, 'exams/detail.html', {
        **context(exam.name, 'exams:index'), 'exam': exam, 'schedules': schedules, 'back_url': reverse('exams:index'),
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def edit_subject(request, pk, schedule_id=None):
    exam = get_object_or_404(exams(), pk=pk)
    schedule = get_object_or_404(scheduled_subjects(exam), pk=schedule_id) if schedule_id is not None else None
    form = ScheduleForm(request.POST if request.method == 'POST' else None, instance=schedule,
                        initial={'exam_date': exam.start_date} if schedule is None else None)
    if request.method == 'POST' and form.is_valid():
        try:
            save_schedule(request.user, exam, form.cleaned_data, schedule)
        except ExamError as error:
            bind_error(form, error)
        else:
            messages.success(request, 'Subject schedule saved.')
            return redirect('exams:detail', pk=pk)
    return render_form(request, 'Edit Exam Subject' if schedule else 'Schedule Subject', 'exams:index', form,
                       reverse('exams:detail', args=[pk]), description=exam.name)


@login_required
@require_http_methods(['GET', 'POST'])
def marks(request, schedule_id, section_id):
    schedule = get_object_or_404(scheduled_subjects(), pk=schedule_id)
    section = get_object_or_404(Section, pk=section_id)
    exam = schedule.exam
    teacher = require_mark_access(request.user, exam, schedule.school_class, section, schedule.subject)
    if not scheduled_sections(schedule, teacher).filter(pk=section.pk).exists():
        if teacher:
            raise ExamAccessDenied
        raise Http404
    roster = list(student_roster(exam, schedule.school_class, section))
    current = {mark.enrollment_id: mark for mark in marks_for_schedule(schedule, section)}
    form = MarksForm(request.POST if request.method == 'POST' else None, roster=roster, marks=current, schedule=schedule)
    if request.method == 'POST' and form.unexpected_rows:
        raise ExamAccessDenied
    if request.method == 'POST' and exam.is_locked:
        messages.error(request, 'This exam is finalized and locked.')
        return redirect('exams:marks', schedule_id=schedule_id, section_id=section_id)
    if request.method == 'POST' and form.is_valid():
        try:
            count = save_marks(request.user, exam, form.cleaned_data['rows'])
        except ExamLocked as error:
            messages.error(request, str(error))
            return redirect('exams:marks', schedule_id=schedule_id, section_id=section_id)
        except ExamError as error:
            bind_error(form, error)
        else:
            messages.success(request, f'Saved {count} mark(s).' if count else 'Marks are up to date.')
            return redirect('exams:marks', schedule_id=schedule_id, section_id=section_id)
    back = reverse('exams:my_marks') if teacher else reverse('exams:detail', args=[exam.pk])
    return render(request, 'exams/marks.html', {
        **context('Enter Marks', 'exams:my_marks' if teacher else 'exams:index', teacher=bool(teacher)),
        'form': form, 'rows': form.table_rows(), 'schedule': schedule, 'exam': exam, 'section_obj': section,
        'back_url': back,
    })


@teacher_required
@require_GET
def my_marks(request):
    teacher = teacher_staff(request.user)
    page = page_for(request, assigned_schedules(teacher) if teacher and teacher.is_active else [])
    return render(request, 'exams/my_marks.html', {
        **context('My Marks', 'exams:my_marks', teacher=True), 'page': page,
        'schedules': [(schedule, scheduled_sections(schedule, teacher)) for schedule in page],
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def finalize(request, pk):
    exam = get_object_or_404(exams(), pk=pk)
    if request.method == 'POST':
        try:
            count = finalize_exam(exam, request.user)
        except ExamError as error:
            messages.error(request, str(error))
            return redirect('exams:detail', pk=pk)
        messages.success(request, f'Finalized {count} result(s). Marks are now locked.')
        return redirect(f"{reverse('exams:results')}?exam={pk}")
    return render(request, 'exams/finalize.html', {
        **context('Finalize Exam', 'exams:index'), 'exam': exam, 'back_url': reverse('exams:detail', args=[pk]),
    })


@admin_required
@require_GET
def result_list(request):
    filters = ResultsFilter(request.GET or None)
    data = filters.cleaned_data if filters.is_valid() else {}
    selected = data.get('exam') or exams().filter(is_locked=True).first()
    matches = results().filter(exam=selected).order_by('enrollment__school_class__display_order', 'class_rank', 'pk')
    if data.get('school_class'):
        matches = matches.filter(enrollment__school_class=data['school_class'])
    if data.get('section'):
        matches = matches.filter(enrollment__section=data['section'])
    return render(request, 'exams/results.html', {
        **context('Results & Rankings', 'exams:results'), 'filters': filters, 'exam': selected,
        'page': page_for(request, matches),
    })


@admin_required
@require_GET
def result_detail(request, pk):
    result = get_object_or_404(results(), pk=pk)
    return render(request, 'exams/result_detail.html', {
        **context('Student Exam Result', 'exams:results'), 'result': result, 'subjects': result_subjects(result),
        'back_url': f"{reverse('exams:results')}?exam={result.exam_id}",
    })


def weekly_context(request, *, teacher_only):
    filters = WeeklyFilter(request.GET or None, auto_id='filter_%s')
    data = filters.cleaned_data if filters.is_valid() else {}
    staff = teacher_staff(request.user) if teacher_only else None
    records = weekly_tests(staff)
    if teacher_only and (not staff or not staff.is_active):
        records = records.none()
    if data.get('week'):
        records = records.filter(week_start=week_bounds(data['week'])[0])
    if data.get('status'):
        records = records.filter(status=data['status'])
    active = 'exams:my_weekly' if teacher_only else 'exams:weekly'
    title = 'My Weekly Tests' if teacher_only else 'Weekly Tests'
    return {
        **context(title, active, teacher=teacher_only),
        'filters': filters, 'page': page_for(request, with_mark_sheets(records)), 'teacher_only': teacher_only,
    }


@admin_required
@require_http_methods(['GET', 'POST'])
def weekly(request):
    generator = WeekGenerationForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and generator.is_valid():
        try:
            count = generate_weekly_tests(**generator.cleaned_data, user=request.user)
        except ExamError as error:
            bind_error(generator, error)
        else:
            messages.success(request, f'Created {count} weekly test(s).')
            return redirect('exams:weekly')
    return render(request, 'exams/weekly.html', {**weekly_context(request, teacher_only=False), 'generator': generator})


@admin_required
@require_POST
def mark_missed(request):
    count = mark_missed_weekly_tests(user=request.user)
    messages.success(request, f'Marked {count} overdue weekly test(s) as missed.')
    return redirect('exams:weekly')


@teacher_required
@require_GET
def my_weekly(request):
    return render(request, 'exams/weekly.html', weekly_context(request, teacher_only=True))


@admin_required
@require_GET
def leaderboard(request):
    filters = LeaderboardFilter(request.GET or None)
    data = filters.cleaned_data if filters.is_valid() else {}
    start, _ = week_bounds(data.get('week_start') or timezone.localdate())
    return render(request, 'exams/leaderboard.html', {
        **context('Weekly Leaderboard', 'exams:leaderboard'), 'filters': filters, 'start': start,
        'leaders': weekly_leaderboard(data),
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def rankings(request):
    form = RankingMonthForm(request.POST if request.method == 'POST' else request.GET or None)
    data = form.cleaned_data if form.is_valid() else {}
    month = data.get('month') or timezone.localdate().replace(day=1)
    if request.method == 'POST' and 'month' in data:
        if request.POST.get('action') == 'view':
            return redirect(f"{reverse('exams:teacher_rankings')}?month={month:%Y-%m}")
        try:
            count = calculate_teacher_rankings(month, request.user)
        except ExamError as error:
            bind_error(form, error)
        else:
            messages.success(request, f'Calculated rankings for {count} teacher(s).')
            return redirect(f"{reverse('exams:teacher_rankings')}?month={month:%Y-%m}")
    return render(request, 'exams/rankings.html', {
        **context('Teacher Rankings', 'exams:teacher_rankings'), 'form': form,
        'month': month, 'page': page_for(request, teacher_rankings(month)),
    })


@admin_required
@require_GET
def grades(request):
    return render(request, 'exams/grades.html', {
        **context('Grading Scale', 'exams:grades'), 'grades': grading_scales(),
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def edit_grade(request, pk=None):
    grade = get_object_or_404(grading_scales(), pk=pk) if pk is not None else None
    form = GradingForm(request.POST if request.method == 'POST' else None, instance=grade)
    if request.method == 'POST' and form.is_valid():
        try:
            save_grade(request.user, form.cleaned_data, grade)
        except ExamError as error:
            bind_error(form, error)
        else:
            messages.success(request, 'Grade saved.')
            return redirect('exams:grades')
    return render_form(request, 'Edit Grade' if grade else 'Add Grade', 'exams:grades', form, reverse('exams:grades'))
