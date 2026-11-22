from dataclasses import dataclass

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.access import admin_required, teacher_required
from accounts.audit import record_event, snapshot
from accounts.models import SystemSettings

from .forms import (AcademicYearForm, ClassSubjectForm, SchoolClassForm, SectionForm, SubjectForm,
                    TimetableFilterForm, TimetablePeriodForm, TimetableSlotForm)
from .models import AcademicYear, ClassSubject, SchoolClass, Section, Subject


@dataclass(frozen=True)
class AcademicPage:
    title: str
    item: str
    model: type
    form: type
    columns: tuple
    ordering: tuple

    @property
    def status_field(self):
        return 'is_current' if self.model is AcademicYear else 'is_active'

    @property
    def audit_fields(self):
        return tuple(self.model._meta.get_field(field).attname for _, field in self.columns) + (self.status_field,)


PAGES = {
    'years': AcademicPage('Academic Years', 'academic year', AcademicYear, AcademicYearForm,
                          (('Academic year', 'year_name'), ('Start date', 'start_date'),
                           ('End date', 'end_date')), ('-start_date', '-pk')),
    'classes': AcademicPage('Classes', 'class', SchoolClass, SchoolClassForm,
                            (('Class', 'class_name'), ('Display order', 'display_order')),
                            ('display_order', 'class_name')),
    'sections': AcademicPage('Sections', 'section', Section, SectionForm,
                             (('Class', 'school_class'), ('Section', 'section_name'),
                              ('Gender', 'gender_type'), ('Capacity', 'capacity')),
                             ('school_class__display_order', 'school_class__class_name', 'section_name')),
    'subjects': AcademicPage('Subjects', 'subject', Subject, SubjectForm,
                             (('Subject', 'subject_name'), ('Code', 'subject_code')), ('subject_name',)),
    'class-subjects': AcademicPage('Class Subjects', 'class-subject mapping', ClassSubject, ClassSubjectForm,
                                   (('Class', 'school_class'), ('Subject', 'subject')),
                                   ('school_class__display_order', 'school_class__class_name',
                                    'subject__subject_name')),
}


def get_page(key):
    if key not in PAGES:
        raise Http404
    return PAGES[key]


def records_for(page, year=None):
    records = page.model.objects.all()
    if page.model is Section:
        records = records.select_related('school_class')
    if page.model is ClassSubject:
        records = records.filter(academic_year=year).select_related('school_class', 'subject')
    return records.order_by(*page.ordering)


def page_context(key, page):
    return {
        'section': 'Academics', 'page_title': page.title, 'key': key,
        'tabs': [(slug, item.title) for slug, item in PAGES.items()],
    }


@admin_required
def academic_home(request):
    return redirect('academics:list', key='years')


@admin_required
def academic_list(request, key):
    page = get_page(key)
    year = AcademicYear.objects.filter(is_current=True).first() if key == 'class-subjects' else None
    return render(request, 'academics/list.html', academic_list_context(request, key, page, year))


def academic_list_context(request, key, page, year):
    records = Paginator(records_for(page, year), 25).get_page(request.GET.get('page'))
    return {
        **page_context(key, page),
        'current_year': year, 'item': page.item, 'page': records,
        'list_title': page.title,
        'headings': [label for label, field in page.columns], 'is_year_list': key == 'years',
        'rows': [
            (record, [getattr(record, field) for label, field in page.columns],
             getattr(record, page.status_field))
            for record in records
        ],
    }


@admin_required
def academic_form(request, key, pk=None):
    page = get_page(key)
    is_post = request.method == 'POST'
    with transaction.atomic():
        if is_post and key in {'years', 'class-subjects'}:
            AcademicYear.lock_calendar()
        year = None
        if key == 'class-subjects':
            year = AcademicYear.objects.filter(is_current=True).first()
            if year is None:
                messages.error(request, 'Set a current academic year before assigning subjects.')
                return redirect('academics:list', key=key)
            if is_post and request.POST.get('academic_year') != str(year.pk):
                messages.error(request, 'The current academic year changed. Reopen the form and try again.')
                return redirect('academics:list', key=key)
        candidates = page.model.objects.filter(academic_year=year) if year else page.model.objects.all()
        if is_post:
            candidates = candidates.select_for_update()
        record = get_object_or_404(candidates, pk=pk) if pk is not None else None
        fields = page.audit_fields + (('academic_year_id',) if year else ())
        before = snapshot(record, fields) if record else None
        form_args = {'data': request.POST if is_post else None, 'instance': record}
        form = page.form(year, **form_args) if year else page.form(**form_args)
        if is_post and form.is_valid():
            try:
                with transaction.atomic():
                    saved = form.save()
                    after = snapshot(saved, fields)
                    if before != after:
                        record_event(request.user, 'Create' if pk is None else 'Update', saved,
                                     before=before, after=after)
            except IntegrityError:
                form.add_error(None, 'This conflicts with an existing record. Review the fields and try again.')
            else:
                messages.success(request, f'{page.item.capitalize()} saved.')
                return redirect('academics:list', key=key)
    return render(request, 'academics/list.html', {
        **academic_list_context(request, key, page, year),
        'page_title': f'{"Edit" if pk is not None else "Add"} {page.item}',
        'form': form, 'back_url': reverse('academics:list', args=[key]),
    })


@admin_required
@require_POST
def academic_status(request, key, pk):
    page = get_page(key)
    action = request.POST.get('active')
    if action not in {'true', 'false'}:
        raise Http404
    desired = action == 'true'
    with transaction.atomic():
        if key in {'years', 'class-subjects'}:
            AcademicYear.lock_calendar()
        candidates = page.model.objects.select_for_update()
        if key == 'class-subjects':
            candidates = candidates.filter(academic_year__is_current=True)
        record = get_object_or_404(candidates, pk=pk)
        if getattr(record, page.status_field) != desired:
            if key == 'years' and desired:
                previous = AcademicYear.objects.filter(is_current=True).exclude(pk=pk).first()
                if previous:
                    record_event(request.user, 'Update', previous, before={'is_current': True},
                                 after={'is_current': False})
            setattr(record, page.status_field, desired)
            update_fields = [page.status_field]
            if page.model is not ClassSubject:
                update_fields.append('updated_at')
            record.save(update_fields=update_fields)
            record_event(request.user, 'Update', record, before={page.status_field: not desired},
                         after={page.status_field: desired})
    messages.success(request, f'{page.item.capitalize()} status saved.')
    return redirect('academics:list', key=key)


def timetable_services():
    from . import services
    return services


def timetable_context(request):
    form = TimetableFilterForm(request.GET or None)
    filters = form.cleaned_data if form.is_valid() else {}
    year = filters.get('academic_year') or AcademicYear.objects.filter(is_current=True).first()
    grid = build_timetable_grid(
        year=year, school_class=filters.get('school_class'), section=filters.get('section'),
        teacher=filters.get('teacher'),
    )
    if not request.GET:
        form.fields['academic_year'].initial = year
    return {'section': 'Academics', 'page_title': 'Timetable', 'filter_form': form,
            'grid': grid, 'query_string': request.GET.urlencode()}


def build_timetable_grid(school_class=None, teacher=None, year=None, section=None):
    from .models import Period, Timetable
    periods = list(Period.objects.all())
    if year is None:
        year = AcademicYear.objects.filter(is_current=True).first()
    slots = Timetable.objects.filter(academic_year=year).select_related(
        'school_class', 'section', 'subject', 'staff', 'period')
    if school_class:
        slots = slots.filter(school_class=school_class)
    if section:
        slots = slots.filter(section=section)
    if teacher:
        slots = slots.filter(staff=teacher)
    cells = {}
    for slot in slots:
        cells.setdefault((slot.day_of_week, slot.period_id), []).append(slot)
    rows = [{'day': day, 'label': label, 'cells': [cells.get((day, period.pk), []) for period in periods]}
            for day, label in enumerate(('Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'))]
    return {'periods': periods, 'rows': rows}


@admin_required
def timetable_grid(request):
    return render(request, 'academics/timetable_grid.html', timetable_context(request))


@admin_required
def timetable_print(request):
    return render(request, 'academics/timetable_print.html', timetable_context(request))


@teacher_required
def timetable_mine(request):
    profile = getattr(request.user, 'profile', None)
    staff = profile.staff if profile else None
    grid = build_timetable_grid(teacher=staff) if staff else None
    return render(request, 'academics/timetable_mine.html', {
        'section': 'Academics', 'page_title': 'My Timetable', 'grid': grid,
        'today': timezone.localdate().weekday(), 'staff': staff,
    })


@admin_required
def timetable_periods(request, pk=None):
    from .models import Period
    services = timetable_services()
    period = get_object_or_404(Period, pk=pk) if pk is not None else None
    setting = SystemSettings.objects.filter(pk='PeriodMinutes').values_list('setting_value', flat=True).first()
    try:
        period_minutes = int(setting)
        if period_minutes <= 0:
            raise ValueError
    except (TypeError, ValueError):
        period_minutes = 45
    initial = {key: getattr(period, key) for key in ('period_no', 'start_time', 'end_time', 'is_break')} if period else None
    form = TimetablePeriodForm(request.POST or None, initial=initial)
    if period:
        form.fields['period_no'].disabled = True
    if request.method == 'POST' and form.is_valid():
        try:
            services.save_period(actor=request.user, **form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, '; '.join(error.messages))
        else:
            messages.success(request, 'Period saved.')
            return redirect('academics:timetable_periods')
    return render(request, 'academics/timetable_periods.html', {
        'section': 'Academics', 'page_title': 'Period setup', 'form': form,
        'periods': Period.objects.all(), 'period_minutes': period_minutes,
    })


@admin_required
def timetable_slot(request, pk=None):
    from .models import Period, Timetable
    from staff.models import TeacherAssignment
    services = timetable_services()
    slot = get_object_or_404(Timetable, pk=pk) if pk is not None else None
    year = slot.academic_year if slot else (get_object_or_404(AcademicYear, pk=request.GET['academic_year'])
                                            if request.GET.get('academic_year') else
                                            AcademicYear.objects.filter(is_current=True).first())
    assignment = TeacherAssignment.objects.filter(academic_year=slot.academic_year, school_class=slot.school_class,
        section=slot.section, subject=slot.subject, staff=slot.staff).first() if slot else None
    initial = {'day': str(slot.day_of_week), 'period': str(slot.period_id), 'assignment': assignment} if slot else None
    form = TimetableSlotForm(request.POST or None, periods=Period.objects.filter(is_break=False),
                             year=year, initial=initial)
    if request.method == 'POST' and form.is_valid():
        try:
            assignment = form.cleaned_data['assignment']
            services.assign_slot(actor=request.user, slot=slot, day_of_week=int(form.cleaned_data['day']),
                                 period=get_object_or_404(Period, pk=form.cleaned_data['period'], is_break=False),
                                 academic_year=assignment.academic_year, school_class=assignment.school_class,
                                 section=assignment.section, subject=assignment.subject, staff=assignment.staff)
        except ValidationError as error:
            form.add_error(None, '; '.join(error.messages))
        else:
            messages.success(request, 'Timetable slot saved.')
            url = reverse('academics:timetable')
            return redirect(f'{url}?{request.GET.urlencode()}' if request.GET else url)
    return render(request, 'academics/timetable_slot.html', {
        'section': 'Academics', 'page_title': 'Edit slot' if slot else 'Add slot', 'form': form,
        'year': year, 'query_string': request.GET.urlencode(),
    })


@admin_required
@require_POST
def timetable_slot_remove(request, pk):
    from .models import Timetable
    slot = get_object_or_404(Timetable, pk=pk)
    try:
        timetable_services().remove_slot(actor=request.user, slot=slot)
    except ValidationError as error:
        messages.error(request, '; '.join(error.messages))
    else:
        messages.success(request, 'Timetable slot removed.')
    return redirect('academics:timetable')
