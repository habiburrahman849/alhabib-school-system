from mimetypes import guess_type

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Exists, OuterRef, Prefetch, Q, Value
from django.db.models.functions import Concat
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from academics.models import AcademicYear, Section
from accounts.access import admin_required, school_role
from accounts.audit import record_event
from accounts.models import SystemSettings

from .forms import (
    DirectoryFilters, EnrollmentForm, EnrollmentStudentForm, GuardianForm, GuardianInteractionForm,
    PlacementFilters, SiblingForm, StudentExitForm,
)
from .locking import lock_student_records
from .models import (
    Guardian, GuardianInteraction, SectionStaffAssignment, Student, StudentEnrollment, StudentSibling, normalize_identity,
)
from .services import audit_change, current_year, next_roll, related_students, student_edit


def module_context(request, title, active='directory'):
    is_admin = school_role(request.user) == 'Admin'
    tabs = [('Admissions & Directory', 'directory')]
    if is_admin:
        tabs += [('Enrollments', 'enrollments'), ('Guardians & Visits', 'guardians'),
                 ('Class Strength & Roster', 'roster')]
    return {
        'section': 'Students', 'page_title': title, 'is_school_admin': is_admin,
        'module_tabs': [{'label': label, 'url': reverse(f'students:{key}'), 'active': key == active}
                        for label, key in tabs],
    }


def placement_filters(request, form_class, year):
    data = request.GET.copy()
    if 'year' not in data and year:
        data['year'] = year.pk
    form = form_class(data)
    form.is_valid()
    return form


def match_students(records, value, include_cnic):
    if not value:
        return records
    parts = Q(registration_no__icontains=value) | Q(gr_no__icontains=value) | Q(full_name_search__icontains=value)
    parts |= Q(father_name__icontains=value) | Q(guardian__phone__icontains=value) | Q(guardian__phone2__icontains=value)
    if include_cnic and normalize_identity(value):
        parts |= Q(guardian__cnic__icontains=normalize_identity(value))
    return records.alias(full_name_search=Concat('first_name', Value(' '), 'last_name')).filter(parts)


def enrollment_records():
    return StudentEnrollment.objects.select_related('academic_year', 'school_class', 'section', 'section__head_teacher')


@login_required
def directory(request):
    context = module_context(request, 'Admissions & Directory')
    year = current_year()
    form = placement_filters(request, DirectoryFilters, year)
    if not context['is_school_admin']:
        form.fields['status'].choices = [item for item in form.fields['status'].choices if item[0] != Student.Status.DRAFT]
    status = form.cleaned_data.get('status')
    drafts = context['is_school_admin'] and status == Student.Status.DRAFT
    chosen = form.cleaned_data.get('year')
    school_class = form.cleaned_data.get('school_class')
    section = form.cleaned_data.get('section')
    enrollment_filter = {'student_id': OuterRef('pk')}
    for field, value in [('academic_year', chosen), ('school_class', school_class), ('section', section)]:
        if value:
            enrollment_filter[field] = value
    students = Student.objects.select_related('guardian')
    if drafts:
        students = students.filter(status=Student.Status.DRAFT, admission_draft__discarded=False)
        if school_class:
            students = students.filter(admission_class=school_class)
        if request.GET.get('year') and chosen:
            students = students.filter(admission_draft__academic_year=chosen)
        if section:
            students = students.filter(admission_draft__data__section=section.pk)
    else:
        students = students.exclude(status=Student.Status.DRAFT)
    if not drafts and ((request.GET.get('year') and chosen) or school_class or section):
        students = students.filter(Exists(StudentEnrollment.objects.filter(**enrollment_filter)))
    if status and status != Student.Status.DRAFT:
        students = students.filter(status=status)
    students = match_students(students, form.cleaned_data.get('q'), context['is_school_admin'])
    display_year = chosen
    placement_scope = {field: value for field, value in enrollment_filter.items() if field != 'student_id'}
    visible = enrollment_records().filter(**placement_scope).order_by('-academic_year__start_date', '-pk')
    students = students.prefetch_related(Prefetch('enrollments', queryset=visible, to_attr='visible_enrollments'))
    return render(request, 'students/directory.html', {
        **context, 'filters': form, 'display_year': display_year, 'drafts': drafts,
        'page': Paginator(students, 25).get_page(request.GET.get('page')),
    })


def student_record(pk, queryset=None):
    records = Student.objects.all() if queryset is None else queryset
    return get_object_or_404(records.exclude(status=Student.Status.DRAFT).select_related('guardian', 'admission_class'), pk=pk)


def profile_context(request, student, tab):
    context = module_context(request, student.full_name)
    labels = [('Overview', 'overview'), ('Enrollment History', 'history'), ('Siblings', 'siblings'),
              ('Guardian & Visits' if context['is_school_admin'] else 'Guardian', 'guardian')]
    tabs = [{
        'label': label, 'url': reverse('students:profile', args=[student.pk]) if slug == 'overview'
        else reverse('students:profile_tab', args=[student.pk, slug]),
        'active': slug == tab,
    } for label, slug in labels]
    return {**context, 'student': student, 'profile_tabs': tabs, 'tab': tab}


def profile_placement(student):
    return enrollment_records().filter(student=student, academic_year__is_current=True).first()


def placement_staff(placement):
    if not placement:
        return None
    return SectionStaffAssignment.objects.filter(
        academic_year=placement.academic_year_id, section=placement.section_id,
    ).select_related('teacher', 'head').first()


def student_interactions(student):
    return GuardianInteraction.objects.filter(
        Q(student=student) | Q(guardian=student.guardian, student__isnull=True)
    ).select_related('guardian', 'student', 'recorded_by')


def quick_interaction(guardian, student=None):
    form = GuardianInteractionForm(guardian, initial={'student': student, 'interaction_type': 'Visit'})
    return form


@login_required
def profile(request, pk, tab='overview'):
    if tab not in {'overview', 'history', 'siblings', 'guardian'}:
        raise Http404
    student = student_record(pk)
    context = profile_context(request, student, tab)
    context['placement'] = profile_placement(student)
    if tab == 'overview':
        context['staff_assignment'] = placement_staff(context['placement'])
        context['automatic_siblings'], context['manual_siblings'] = related_students(student)
        context['exits'] = student.exits.select_related('recorded_by')
    elif tab == 'history':
        context['history'] = enrollment_records().filter(student=student).order_by('-academic_year__start_date', '-pk')
    elif tab == 'siblings':
        context['automatic_siblings'], context['manual_siblings'] = related_students(student)
        if context['is_school_admin']:
            context['sibling_form'] = SiblingForm(student)
    if tab in {'overview', 'guardian'} and context['is_school_admin']:
        interactions = student_interactions(student)
        context.update(
            interactions=interactions if tab == 'guardian' else interactions[:3],
            open_interactions=interactions.filter(status=GuardianInteraction.Status.OPEN).count(),
            quick_form=quick_interaction(student.guardian, student),
        )
    return render(request, 'students/profile.html', context)


@login_required
@require_GET
def print_profile(request, pk):
    student = student_record(pk)
    name = SystemSettings.objects.filter(pk='SchoolName').values_list('setting_value', flat=True).first()
    if request.GET.get('print') == '1':
        record_event(request.user, 'Print', student, after={'format': 'A4 print'})
    return render(request, 'students/print.html', {
        **module_context(request, student.full_name), 'student': student,
        'school_name': name or 'Al-Habib School',
        'placement': profile_placement(student), 'exit': student.exits.first(),
        'auto_print': request.GET.get('print') == '1',
    })


@login_required
@require_GET
def photo(request, pk):
    student = get_object_or_404(Student.objects.exclude(status=Student.Status.DRAFT).only('photo'), pk=pk)
    if not student.photo:
        raise Http404
    try:
        file = student.photo.open('rb')
    except FileNotFoundError as error:
        raise Http404 from error
    response = FileResponse(file, content_type=guess_type(student.photo.name)[0] or 'application/octet-stream')
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@admin_required
@require_GET
def certificate(request, pk):
    student = get_object_or_404(Student.objects.exclude(status=Student.Status.DRAFT).only('character_certificate_file'), pk=pk)
    file = student.character_certificate_file
    if not file:
        raise Http404
    try:
        stream = file.open('rb')
    except FileNotFoundError as error:
        raise Http404 from error
    extension = file.name.rsplit('.', 1)[-1]
    response = FileResponse(stream, as_attachment=True, filename=f'character-certificate.{extension}')
    record_event(request.user, 'Print', student, after={'format': 'Character certificate download'})
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@admin_required
def edit_student(request, pk):
    is_post = request.method == 'POST'
    url = reverse('students:profile', args=[pk])
    context, saved = student_edit(request.user, pk, request.POST if is_post else None, request.FILES if is_post else None)
    if saved:
        messages.success(request, 'Student profile saved.')
        return redirect(url)
    return render(request, 'students/edit_student.html', {
        **module_context(request, f'Edit {context["student"].full_name}'), **context, 'back_url': url,
    })


@admin_required
def record_exit(request, pk):
    data = request.POST if request.method == 'POST' else None
    with transaction.atomic():
        if data is not None:
            lock_student_records()
        student = student_record(pk)
        form = StudentExitForm(student, data)
        if data is not None and form.is_valid():
            entry = form.save(commit=False)
            entry.student = student
            entry.recorded_by = request.user
            entry.save()
            audit_change(request.user, 'Create', entry, form)
            if student.exits.first().pk == entry.pk and student.status != entry.student_status:
                previous = student.status
                student.status = entry.student_status
                student.save(update_fields=['status', 'updated_at'])
                record_event(request.user, 'Update', student, before={'status': previous}, after={'status': student.status})
            messages.success(request, 'Student exit recorded.')
            return redirect('students:profile', pk=pk)
    return render(request, 'students/form.html', {
        **module_context(request, 'Record student exit'), 'form': form,
        'description': student.full_name, 'back_url': reverse('students:profile', args=[pk]),
    })


@admin_required
@require_POST
def add_sibling(request, pk):
    with transaction.atomic():
        lock_student_records()
        student = student_record(pk)
        form = SiblingForm(student, request.POST)
        if form.is_valid():
            sibling = form.cleaned_data['sibling_student']
            first, second = sorted((student.pk, sibling.pk))
            exists = StudentSibling.objects.filter(
                Q(student_id=first, sibling_student_id=second) | Q(student_id=second, sibling_student_id=first)
            ).exists()
            if not exists:
                link = StudentSibling.objects.create(student_id=first, sibling_student_id=second)
                audit_change(request.user, 'Create', link, form)
                messages.success(request, 'Sibling link added.')
                return redirect('students:profile_tab', pk=pk, tab='siblings')
            form.add_error('sibling_student', 'These students are already linked.')
    automatic, manual = related_students(student)
    return render(request, 'students/profile.html', {
        **profile_context(request, student, 'siblings'), 'sibling_form': form,
        'automatic_siblings': automatic, 'manual_siblings': manual,
    })


@admin_required
def enrollments(request):
    form = placement_filters(request, PlacementFilters, current_year())
    records = enrollment_records().select_related('student', 'student__guardian')
    for field, filter_name in [('academic_year', 'year'), ('school_class', 'school_class'), ('section', 'section')]:
        if value := form.cleaned_data.get(filter_name):
            records = records.filter(**{field: value})
    if query := form.cleaned_data.get('q'):
        records = records.filter(student__in=match_students(Student.objects.all(), query, True))
    records = records.order_by('-academic_year__start_date', 'school_class__display_order', 'school_class__class_name',
                               'section__section_name', 'roll_no', 'pk')
    return render(request, 'students/enrollments.html', {
        **module_context(request, 'Enrollments', 'enrollments'), 'filters': form,
        'page': Paginator(records, 25).get_page(request.GET.get('page')),
    })


@admin_required
def enrollment_form(request, pk=None):
    data = request.POST if request.method == 'POST' else None
    pick = None
    back = reverse('students:enrollments')
    with transaction.atomic():
        if data is not None:
            lock_student_records()
        record = get_object_or_404(enrollment_records().select_related('student'), pk=pk) if pk is not None else None
        student = record.student if record else None
        if record is None:
            selected = request.GET.get('student', '')
            pick = EnrollmentStudentForm(data, initial={'student': selected})
            if data is not None and pick.is_valid():
                student = pick.cleaned_data['student']
        form = EnrollmentForm(data, year=current_year(), student=student, instance=record, prefix='enrollment')
        if data is not None and form.is_valid() and student is not None:
            try:
                with transaction.atomic():
                    if not record or form.has_changed():
                        saved = form.save()
                        audit_change(request.user, 'Update' if record else 'Create', saved, form)
            except IntegrityError:
                form.add_error(None, 'That student or roll number is already enrolled for the chosen placement.')
            else:
                messages.success(request, 'Enrollment saved.')
                return redirect(back)
    return render(request, 'students/form.html', {
        **module_context(request, 'Edit enrollment' if record else 'Add enrollment', 'enrollments'),
        'form': form, 'pick': pick, 'back_url': back, 'placement_form': True,
        'description': record.student.full_name if record else '',
    })


@admin_required
@require_GET
def suggested_roll(request):
    try:
        year_id, class_id, section_id = (int(request.GET.get(field, '')) for field in ('year', 'class', 'section'))
        exclude = int(request.GET['exclude']) if request.GET.get('exclude') else None
    except ValueError:
        return JsonResponse({'roll_no': None}, status=400)
    if min(year_id, class_id, section_id) < 1 or max(year_id, class_id, section_id, exclude or 0) > 2**63 - 1:
        return JsonResponse({'roll_no': None}, status=400)
    section = get_object_or_404(Section, pk=section_id, school_class_id=class_id)
    year = get_object_or_404(AcademicYear, pk=year_id)
    return JsonResponse({'roll_no': next_roll(year, section.school_class_id, section, exclude_pk=exclude)})


@admin_required
def guardians(request):
    query = request.GET.get('q', '').strip()[:150]
    records = Guardian.objects.all()
    if query:
        filters = (Q(full_name__icontains=query) | Q(phone__icontains=query)
                   | Q(phone2__icontains=query) | Q(whatsapp__icontains=query))
        if identity := normalize_identity(query):
            filters |= Q(cnic__icontains=identity)
        records = records.filter(filters)
    return render(request, 'students/guardians.html', {
        **module_context(request, 'Guardians & Visits', 'guardians'), 'query': query,
        'page': Paginator(records, 25).get_page(request.GET.get('page')),
    })


@admin_required
def guardian_profile(request, pk):
    guardian = get_object_or_404(Guardian, pk=pk)
    history = guardian.interactions.select_related('student', 'recorded_by')
    return render(request, 'students/guardian_profile.html', {
        **module_context(request, guardian.full_name, 'guardians'), 'guardian': guardian,
        'page': Paginator(history, 25).get_page(request.GET.get('page')),
        'open_interactions': history.filter(status=GuardianInteraction.Status.OPEN).count(),
        'quick_form': quick_interaction(guardian),
    })


@admin_required
def guardian_form(request, pk=None):
    is_post = request.method == 'POST'
    with transaction.atomic():
        if is_post:
            lock_student_records()
        guardian = get_object_or_404(Guardian, pk=pk) if pk is not None else None
        form = GuardianForm(request.POST if is_post else None, instance=guardian)
        if is_post and form.is_valid():
            if guardian is None or form.has_changed():
                saved = form.save()
                audit_change(request.user, 'Create' if guardian is None else 'Update', saved, form)
            messages.success(request, 'Guardian saved.')
            return redirect('students:guardian_profile', pk=form.instance.pk)
    return render(request, 'students/form.html', {
        **module_context(request, 'Edit guardian' if guardian else 'Add guardian', 'guardians'),
        'form': form, 'back_url': reverse('students:guardian_profile', args=[pk]) if guardian else reverse('students:guardians'),
    })


@admin_required
def interaction_form(request, pk, interaction_pk=None):
    is_post = request.method == 'POST'
    with transaction.atomic():
        if is_post:
            lock_student_records()
        guardian = get_object_or_404(Guardian, pk=pk)
        source_student = None
        if is_post and interaction_pk is None and request.POST.get('source_student', '').isdigit():
            source_student = get_object_or_404(guardian.students, pk=request.POST['source_student'])
        interaction = (get_object_or_404(guardian.interactions, pk=interaction_pk)
                       if interaction_pk is not None else None)
        form = GuardianInteractionForm(guardian, request.POST if is_post else None, instance=interaction)
        if source_student:
            form.fields['student'].disabled = True
            form.initial['student'] = source_student.pk
        if is_post and form.is_valid():
            if interaction is None or form.has_changed():
                if interaction is None:
                    form.instance.guardian = guardian
                    form.instance.recorded_by = request.user
                saved = form.save()
                audit_change(request.user, 'Create' if interaction is None else 'Update', saved, form)
            messages.success(request, 'Interaction saved.')
            if source_student:
                return redirect('students:profile', pk=source_student.pk)
            return redirect('students:guardian_profile', pk=pk)
    return render(request, 'students/form.html', {
        **module_context(request, 'Edit interaction' if interaction else 'Log interaction', 'guardians'),
        'form': form, 'description': guardian.full_name,
        'back_url': reverse('students:guardian_profile', args=[pk]),
    })


@admin_required
@require_POST
def interaction_status(request, pk, interaction_pk):
    status = request.POST.get('status')
    if status not in GuardianInteraction.Status.values:
        raise Http404
    with transaction.atomic():
        lock_student_records()
        entry = get_object_or_404(GuardianInteraction, guardian_id=pk, pk=interaction_pk)
        if entry.status != status:
            before = entry.status
            entry.status = status
            entry.save(update_fields=['status', 'updated_at'])
            record_event(request.user, 'Update', entry, before={'status': before}, after={'status': status})
    return redirect('students:guardian_profile', pk=pk)
