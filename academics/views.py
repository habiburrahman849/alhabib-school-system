from dataclasses import dataclass

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from accounts.access import admin_required
from accounts.audit import record_event, snapshot

from .forms import AcademicYearForm, ClassSubjectForm, SchoolClassForm, SectionForm, SubjectForm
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
