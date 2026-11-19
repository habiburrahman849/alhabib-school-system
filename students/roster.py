from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Prefetch, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from academics.models import AcademicYear, SchoolClass, Section
from accounts.access import admin_required

from .forms import DirectoryFilters, SectionStaffForm
from .locking import lock_student_records
from .models import SectionStaffAssignment, Student, StudentEnrollment
from .services import audit_change, current_year
from .views import enrollment_records, match_students, module_context, placement_filters


class RosterFilters(DirectoryFilters):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['year'].empty_label = 'Select an academic year'
        self.fields['status'].choices = [item for item in self.fields['status'].choices if item[0] != Student.Status.DRAFT]
        self.fields['q'].widget.attrs['placeholder'] = 'Name, registration no., or GR no.'


def counts(path=''):
    return {
        'active': Count('pk', filter=Q(**{f'{path}status': Student.Status.ACTIVE})),
        'boys': Count('pk', filter=Q(**{f'{path}status': Student.Status.ACTIVE, f'{path}gender': Student.Gender.MALE})),
        'girls': Count('pk', filter=Q(**{f'{path}status': Student.Status.ACTIVE, f'{path}gender': Student.Gender.FEMALE})),
        'left': Count('pk', filter=Q(**{f'{path}status': Student.Status.LEFT})),
        'migrated': Count('pk', filter=Q(**{f'{path}status': Student.Status.MIGRATED})),
        'alumni': Count('pk', filter=Q(**{f'{path}status': Student.Status.ALUMNI})),
    }


@admin_required
def roster(request):
    filters = placement_filters(request, RosterFilters, current_year())
    context = {'filters': filters, **module_context(request, 'Class Strength & Roster', 'roster')}
    year = filters.cleaned_data.get('year')
    if year is None:
        return render(request, 'students/roster.html', context)

    school_class, section = (filters.cleaned_data.get(key) for key in ('school_class', 'section'))
    placements = StudentEnrollment.objects.filter(academic_year=year)
    matching = placements
    sections = Section.objects.filter(is_active=True, school_class__is_active=True)
    if school_class:
        matching = matching.filter(school_class=school_class)
        sections = sections.filter(school_class=school_class)
    if section:
        matching = matching.filter(section=section)
        sections = sections.filter(pk=section.pk)

    unplaced = Q(has_placement=False, admission_date__lte=year.end_date)
    if school_class:
        unplaced &= Q(admission_class=school_class)
    scope = Q(has_match=True) if section else Q(has_match=True) | unplaced
    records = Student.objects.exclude(status=Student.Status.DRAFT).alias(
        has_placement=Exists(placements.filter(student_id=OuterRef('pk'))),
        has_match=Exists(matching.filter(student_id=OuterRef('pk'))),
    ).filter(scope)
    query = filters.cleaned_data.get('q')
    status = filters.cleaned_data.get('status')
    records = match_students(records, query, include_cnic=False)
    if status:
        records = records.filter(status=status)

    grouped = {row['section_id']: row for row in matching.filter(student__in=records)
               .order_by().values('section_id').annotate(**counts('student__'))}
    staff = {row.section_id: row for row in SectionStaffAssignment.objects.filter(academic_year=year)
             .select_related('teacher', 'head')}
    visible_sections = Section.objects.filter(pk__in=grouped)
    if not query and not status:
        visible_sections |= sections
    rows = [
        (item.school_class, item, grouped.get(item.pk, {}), staff.get(item.pk))
        for item in visible_sections.select_related('school_class', 'head_teacher')
        .order_by('school_class__display_order', 'school_class__class_name', 'section_name')
    ]
    missing = records.filter(has_placement=False).order_by().values('admission_class_id').annotate(**counts())
    missing = {row['admission_class_id']: row for row in missing}
    for item in SchoolClass.objects.filter(pk__in=missing):
        row = missing[item.pk]
        rows.append((item, None, {**row, 'ghost': row['active'], 'active': 0, 'boys': 0, 'girls': 0}, None))

    displayed = enrollment_records().filter(academic_year=year)
    records = records.select_related('admission_class').prefetch_related(
        Prefetch('enrollments', queryset=displayed, to_attr='visible_enrollments'),
    )
    return render(request, 'students/roster.html', {
        **context, 'year': year, 'rows': rows,
        'school_strength': placements.filter(student__status=Student.Status.ACTIVE).count(),
        'page': Paginator(records, 25).get_page(request.GET.get('page')),
    })


@admin_required
def assign_staff(request, year_pk, section_pk):
    year = get_object_or_404(AcademicYear, pk=year_pk)
    section = get_object_or_404(Section.objects.select_related('school_class'), pk=section_pk)
    back = f'{reverse("students:roster")}?year={year.pk}&section={section.pk}'
    data = request.POST if request.method == 'POST' else None
    with transaction.atomic():
        if data is not None:
            lock_student_records()
        assignment = SectionStaffAssignment.objects.filter(academic_year=year, section=section).first()
        form = SectionStaffForm(data, instance=assignment)
        if data is not None and form.is_valid():
            if form.has_changed():
                saved = form.save(commit=False)
                saved.academic_year = year
                saved.section = section
                saved.save()
                audit_change(request.user, 'Update' if assignment else 'Create', saved, form)
            messages.success(request, 'Class staff assignment saved.')
            return redirect(back)
    return render(request, 'students/form.html', {
        **module_context(request, 'Assign class staff', 'roster'), 'form': form, 'back_url': back,
        'description': f'{section.school_class} / {section.section_name} · {year.year_name}',
    })
