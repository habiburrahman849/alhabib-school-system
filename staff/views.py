from mimetypes import guess_type

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from accounts.access import admin_required, staff_required, teacher_required
from accounts.models import SystemSettings

from .exceptions import StaffRuleError
from .forms import AccountLinkForm, AssignmentForm, LeaveForm, SectionHeadForm, StaffFilter, TeacherAccountForm
from .models import Staff, StaffWizard
from .selectors import assignment_records, section_records, staff_records, teacher_staff
from .services import (
    LAST_STEP, audit_staff_print, deactivate_staff, link_teacher_account, process_staff_wizard,
    save_assignment, set_section_head, wizard_documents, wizard_form,
)
from .wizard_forms import DOCUMENTS


STAFF_TABS = (
    ('Staff Directory', 'staff:directory'),
    ('Teacher Assignments', 'staff:assignments'),
    ('Attendance Board', 'attendance:board'),
    ('Hours Ranking', 'attendance:ranking'),
    ('Holidays', 'attendance:holidays'),
)


def phase3_context(title, active='staff:directory'):
    return {
        'section': 'Staff & Attendance', 'page_title': title,
        'phase3_tabs': [{'label': label, 'url': reverse(route), 'active': active == route}
                        for label, route in STAFF_TABS],
    }


def render_form(request, form, title, back, active='staff:directory', **details):
    return render(request, 'staff/form.html', {
        **phase3_context(title, active), 'form': form, 'back_url': back, **details,
    })


@admin_required
def directory(request):
    filters = StaffFilter(request.GET or None)
    data = filters.cleaned_data if filters.is_valid() else {}
    records = staff_records(search=data.get('q', ''), staff_type=data.get('staff_type', ''), state=data.get('state', ''))
    return render(request, 'staff/directory.html', {
        **phase3_context('Staff Directory'), 'filters': filters,
        'page': Paginator(records, 25).get_page(request.GET.get('page')),
        'draft_view': data.get('state') == 'Draft',
    })


@admin_required
def profile(request, pk):
    staff = get_object_or_404(staff_records(), pk=pk)
    return render(request, 'staff/profile.html', {
        **phase3_context(staff.full_name), 'staff': staff, 'assignments': assignment_records(staff=staff),
        'documents': [(name, DOCUMENTS[name][0], entry) for name, entry in wizard_documents(staff).items()],
    })


STEP_TITLES = ('Basic Details', 'Education & Specialization', 'Experience Details',
               'Salary & Portal Login', 'Attachments & Finalize')


def wizard_url(staff, wizard, step):
    route = 'staff:edit_draft' if wizard else 'staff:edit'
    return f"{reverse(route, args=[staff.pk])}?step={step}"


def parse_step(value):
    if value not in {str(number) for number in range(1, LAST_STEP + 1)}:
        raise Http404
    return int(value)


@admin_required
@never_cache
@require_http_methods(['GET', 'POST'])
def edit_staff(request, pk=None, resume=False):
    staff = get_object_or_404(Staff.objects.select_related('user_profile__user'), pk=pk) if pk else None
    wizard = StaffWizard.objects.filter(staff=staff).first() if staff else None
    if resume and not wizard:
        if staff.status != Staff.Status.DRAFT:
            return redirect('staff:profile', pk=pk)
        raise Http404
    duplicate = None
    if request.method == 'POST':
        step = parse_step(request.POST.get('step', '1'))
        action = request.POST.get('action')
        main_action = 'finalize' if step == LAST_STEP else 'next'
        if action not in {'save', main_action}:
            raise Http404
        result = process_staff_wizard(request.user, pk, step, action, request.POST, request.FILES)
        staff, wizard, step = result.staff, result.wizard, result.step
        if result.event == 'finalize':
            if result.password:
                return staff_success(request, staff, result.username, result.password)
            return redirect('staff:success', pk=staff.pk)
        if result.event == 'save':
            messages.success(request, 'Staff draft saved.')
            return redirect(f"{reverse('staff:directory')}?state=Draft")
        if result.event == 'next':
            return redirect(wizard_url(staff, wizard, step + 1))
        if result.event == 'stale':
            messages.error(request, 'This staff draft changed in another window. The latest version is shown.')
            return redirect(wizard_url(staff, wizard, step) if staff else reverse('staff:add'))
        form, duplicate = result.form, result.duplicate
    else:
        furthest = min((wizard.completed_step if wizard else 0) + 1, LAST_STEP)
        step = parse_step(request.GET.get('step', str(furthest if wizard else 1)))
        if step > furthest:
            raise Http404
        form = wizard_form(step, staff, wizard)

    completed = wizard.completed_step if wizard else 0
    documents = wizard_documents(staff, wizard) if step == LAST_STEP else {}
    rows = [(form[name], documents.get(name, {}).get('filename', ''), status)
            for name, (_, status) in DOCUMENTS.items()] if step == LAST_STEP else ()
    links = [(num, title, wizard_url(staff, wizard, num) if num <= completed else '')
             for num, title in enumerate(STEP_TITLES, start=1)]
    existing = staff and staff.status != Staff.Status.DRAFT
    title = 'Edit staff' if existing else 'Resume staff draft' if wizard else 'Add staff / teacher'
    return render(request, 'staff/wizard.html', {
        'section': 'Staff & Attendance', 'page_title': title, 'staff': staff, 'existing_staff': existing,
        'form': form, 'wizard': wizard, 'step': step, 'step_title': STEP_TITLES[step - 1], 'steps': links,
        'progress': completed * 20, 'back': wizard_url(staff, wizard, step - 1) if wizard and step > 1 else '',
        'document_rows': rows, 'duplicate': duplicate,
    })


def staff_success(request, staff, username='', password=''):
    return render(request, 'staff/congratulations.html', {
        'section': 'Staff & Attendance', 'page_title': 'Staff record saved', 'staff': staff,
        'portal_username': username, 'temporary_password': password,
    })


@admin_required
@never_cache
@require_GET
def congratulations(request, pk):
    return staff_success(request, get_object_or_404(staff_records(), pk=pk))


@admin_required
@never_cache
@require_GET
def print_profile(request, pk):
    staff = get_object_or_404(staff_records(), pk=pk)
    letterhead = dict(SystemSettings.objects.filter(pk__in=('SchoolName', 'Address', 'Phone'))
                      .values_list('setting_key', 'setting_value'))
    auto_print = request.GET.get('print') == '1'
    if auto_print:
        audit_staff_print(staff, request.user)
    return render(request, 'staff/print.html', {
        'staff': staff, 'letterhead': letterhead, 'auto_print': auto_print,
        'checklist': [(label, bool(getattr(staff, name))) for name, (label, _) in DOCUMENTS.items()],
    })


@admin_required
@never_cache
@require_GET
def staff_document(request, pk, field):
    if field not in DOCUMENTS:
        raise Http404
    staff = get_object_or_404(Staff, pk=pk)
    wizard = StaffWizard.objects.filter(staff=staff).first() if request.GET.get('draft') == '1' else None
    entry = wizard_documents(staff, wizard).get(field)
    if not entry:
        raise Http404
    try:
        stream = getattr(staff, field).storage.open(entry['path'], 'rb')
    except FileNotFoundError as error:
        raise Http404 from error
    content_type = guess_type(entry['path'])[0] or 'application/octet-stream'
    inline = (
        content_type in {'image/jpeg', 'image/png', 'application/pdf'}
        and (field == 'photo' or request.GET.get('preview') == '1')
        and request.GET.get('download') != '1'
    )
    response = FileResponse(stream, as_attachment=not inline, filename=entry['filename'], content_type=content_type)
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@staff_required
def portal(request):
    return render(request, 'staff/portal.html', {
        'page_title': 'My Dashboard', 'staff': request.user.profile.staff,
    })


@admin_required
def deactivate(request, pk):
    staff = get_object_or_404(staff_records(), pk=pk)
    form = LeaveForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            deactivate_staff(staff, request.user, form.cleaned_data['leave_date'])
        except StaffRuleError as error:
            form.add_error('leave_date', str(error))
        else:
            messages.success(request, 'Staff record deactivated.')
            return redirect('staff:profile', pk=pk)
    return render_form(request, form, f'Deactivate {staff.full_name}', reverse('staff:profile', args=[pk]),
                       submit_label='Deactivate')


@admin_required
def teacher_account(request, pk):
    staff = get_object_or_404(staff_records(staff_type=Staff.Type.TEACHER), pk=pk, is_active=True)
    mode = request.POST.get('mode') if request.method == 'POST' else request.GET.get('mode')
    creating = mode == 'create'
    form_type = TeacherAccountForm if creating else AccountLinkForm
    form = form_type(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        options = {'creation_form': form} if creating else {'account': form.cleaned_data['account']}
        try:
            link_teacher_account(staff, request.user, **options)
        except StaffRuleError as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, 'Teacher account linked.')
            return redirect('staff:profile', pk=pk)
    return render_form(request, form, f'{"Create" if creating else "Link"} teacher account',
                       reverse('staff:profile', args=[pk]), mode='create' if creating else 'link',
                       alternate_url=reverse('staff:account', args=[pk]) + ('?mode=link' if creating else '?mode=create'),
                       alternate_label='Link an existing account' if creating else 'Create an account')


@admin_required
def assignments(request):
    records = assignment_records()
    return render(request, 'staff/assignments.html', {
        **phase3_context('Teacher Assignments', 'staff:assignments'), 'sections': section_records(),
        'page': Paginator(records, 25).get_page(request.GET.get('page')),
    })


@admin_required
def edit_assignment(request, pk=None):
    assignment = get_object_or_404(assignment_records(), pk=pk) if pk is not None else None
    form = AssignmentForm(request.POST if request.method == 'POST' else None, instance=assignment)
    if request.method == 'POST' and form.is_valid():
        try:
            save_assignment(form, request.user)
        except StaffRuleError as error:
            form.add_error(None, str(error))
        else:
            messages.success(request, 'Teacher assignment saved.')
            return redirect('staff:assignments')
    return render_form(request, form, 'Edit assignment' if assignment else 'Add assignment',
                       reverse('staff:assignments'), 'staff:assignments', placement=True)


@admin_required
def section_head(request, pk):
    section = get_object_or_404(section_records(), pk=pk)
    form = SectionHeadForm(request.POST if request.method == 'POST' else None, initial={'teacher': section.head_teacher_id})
    if request.method == 'POST' and form.is_valid():
        try:
            set_section_head(section, form.cleaned_data['teacher'], request.user)
        except StaffRuleError as error:
            form.add_error('teacher', str(error))
        else:
            messages.success(request, 'Section head saved.')
            return redirect('staff:assignments')
    return render_form(request, form, f'Head teacher for {section}', reverse('staff:assignments'), 'staff:assignments')


@teacher_required
def my_assignments(request):
    staff = teacher_staff(request.user)
    return render(request, 'staff/my_assignments.html', {
        'page_title': 'My Classes', 'teacher_assignments': assignment_records(staff=staff) if staff else [],
    })
