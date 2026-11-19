from mimetypes import guess_type
from datetime import date
from pathlib import PurePosixPath

from django.contrib import messages
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET

from academics.models import SchoolClass, Section
from accounts.access import admin_required
from accounts.audit import record_event
from accounts.models import SystemSettings

from .admission_forms import UPLOAD_FIELDS, FEE_FIELDS, formatted_cnic
from .models import AdmissionDraft, AdmissionFeePlan, Student, available_registration
from .services import LAST_STEP, current_year, process_admission, related_students, wizard_form
from .views import enrollment_records, module_context


STEP_TITLES = ('Student basic details', 'Father & guardian', 'Other information & siblings', 'Student fee plan', 'Upload documents')
REQUIRED_FIELDS = {
    1: ('first_name', 'gender', 'date_of_birth', 'admission_date', 'admission_class', 'section'),
    2: ('father_name', 'is_orphan', 'guardian_mode', 'existing_guardian',
        'guardian_full_name', 'guardian_relation', 'guardian_student_relation', 'guardian_cnic', 'guardian_phone'),
    3: ('home_address', 'is_hafiz_ul_quran', 'sibling_check'),
    4: FEE_FIELDS[:-1],
    5: ('parent_cnic_front', 'parent_cnic_back', 'photo'),
}
DOCUMENT_ORDER = ('parent_cnic_front', 'parent_cnic_back', 'character_certificate_file',
                  'school_leaving_certificate_file',
                  'photo', 'form_b_file', 'domicile_file', 'other_document_file')


def admission_url(pk, step):
    return f'{reverse("students:edit_draft", args=[pk])}?step={step}'


def step_number(value):
    if value not in {'1', '2', '3', '4', '5'}:
        raise Http404
    return int(value)


@admin_required
def admit(request, pk=None):
    if request.method == 'POST':
        step = step_number(request.POST.get('step', '1'))
        result = process_admission(request.user, pk, step, request.POST.get('action'), request.POST, request.FILES)
        draft = result.draft
        if result.event == 'finalized':
            return redirect('students:admission_success', pk=draft.student_id)
        if result.event in {'discarded', 'save'}:
            messages.success(request, 'Draft discarded.' if result.event == 'discarded' else 'Draft saved.')
            return redirect(f'{reverse("students:directory")}?status=Draft')
        if result.event in {'next', 'stale'}:
            if result.event == 'stale':
                messages.error(request, 'This draft changed in another window. The latest version is shown.')
            return redirect(admission_url(draft.student_id, step + 1 if result.event == 'next' else result.step))
        step, form, duplicate = result.step, result.form, result.duplicate
    else:
        draft = get_object_or_404(AdmissionDraft.objects.select_related('student', 'academic_year'), student_id=pk) if pk else None
        if draft and draft.discarded:
            return render(request, 'students/discarded.html', {
                **module_context(request, 'Draft discarded'), 'draft': draft,
            })
        if draft and draft.student.status != Student.Status.DRAFT:
            return redirect('students:admission_success', pk=pk)
        furthest = min(draft.completed_step + 1, LAST_STEP) if draft else 1
        step = step_number(request.GET.get('step', str(furthest)))
        if step > furthest:
            raise Http404
        form = wizard_form(step, (draft.academic_year if draft else None) or current_year(), draft)
        duplicate = None

    year = (draft.academic_year if draft else None) or current_year()
    completed = draft.completed_step if draft else 0
    required = REQUIRED_FIELDS[step]
    if step == LAST_STEP and form.transfer:
        required += ('character_certificate_file', 'school_leaving_certificate_file')
    tabs = [(index, title, admission_url(draft.student_id, index) if draft and index <= completed else '')
            for index, title in enumerate(STEP_TITLES, start=1)]
    return render(request, 'students/admit.html', {
        **module_context(request, 'Resume admission' if pk else 'New admission'),
        'form': form, 'draft': draft, 'step': step, 'step_title': STEP_TITLES[step - 1],
        'tabs': tabs, 'progress': completed * 20, 'year': year, 'duplicate': duplicate,
        'back': admission_url(draft.student_id, step - 1) if draft and step > 1 else '',
        'required_fields': required,
        'document_rows': document_rows(form, draft, required) if step == LAST_STEP else (),
    })


@admin_required
@require_GET
def registration_preview(request):
    try:
        year = date.fromisoformat(request.GET.get('date', '')).year
    except ValueError:
        raise Http404
    return JsonResponse({'registration_no': available_registration(year)})


DOCUMENT_LABELS = {
    'photo': 'Student picture', 'character_certificate_file': 'Character certificate', 'form_b_file': 'Form B scan',
    'parent_cnic_file': 'Parent / guardian CNIC scan', 'domicile_file': 'Domicile scan', 'other_document_file': 'Other document',
    'parent_cnic_front': 'Parent CNIC front', 'parent_cnic_back': 'Parent CNIC back',
    'school_leaving_certificate_file': 'School Leaving Certificate',
}


def document_rows(form, draft, required):
    originals = draft.data.get('upload_names', {}) if draft else {}
    rows = []
    for name in DOCUMENT_ORDER:
        saved = getattr(draft.student, name) if draft else None
        filename = originals.get(name, PurePosixPath(saved.name).name) if saved else ''
        rows.append((form[name], filename, 'Mandatory' if name in required else
                     'Recommended' if name == 'form_b_file' else 'Optional'))
    return rows


@admin_required
@require_GET
def congratulations(request, pk):
    draft = get_object_or_404(AdmissionDraft.objects.select_related('student'), student_id=pk, discarded=False)
    if draft.student.status == Student.Status.DRAFT:
        raise Http404
    placement = get_object_or_404(enrollment_records(), student_id=pk, academic_year_id=draft.academic_year_id)
    return render(request, 'students/congratulations.html', {
        **module_context(request, 'Admission complete'), 'student': draft.student, 'placement': placement,
        'fee_plan': AdmissionFeePlan.objects.filter(student=draft.student).first(),
    })


@admin_required
@require_GET
def admission_print(request, pk):
    student = get_object_or_404(Student.objects.exclude(status=Student.Status.DRAFT).select_related('guardian'), pk=pk)
    draft = AdmissionDraft.objects.filter(student=student, discarded=False).first()
    enrollments = enrollment_records().filter(student=student)
    placement = (enrollments.filter(academic_year=draft.academic_year).first() if draft
                 else enrollments.order_by('academic_year__start_date').first())
    letterhead = dict(SystemSettings.objects.filter(pk__in=('SchoolName', 'Address', 'Phone'))
                      .values_list('setting_key', 'setting_value'))
    automatic, linked = related_students(student)
    checklist = [(DOCUMENT_LABELS[name], bool(getattr(student, name))) for name in DOCUMENT_ORDER]
    if request.GET.get('print') == '1':
        record_event(request.user, 'Print', student, after={'format': 'School admission form'})
    return render(request, 'students/admission_print.html', {
        **module_context(request, 'Admission form'), 'student': student, 'placement': placement,
        'fee_plan': AdmissionFeePlan.objects.filter(student=student).first(), 'letterhead': letterhead,
        'guardian_cnic': formatted_cnic(student.guardian.cnic), 'automatic_siblings': automatic, 'manual_siblings': linked,
        'checklist_rows': zip(checklist[:4], checklist[4:]),
        'auto_print': request.GET.get('print') == '1',
    })


@admin_required
@require_GET
def admission_document(request, pk, field):
    if field not in UPLOAD_FIELDS:
        raise Http404
    student = get_object_or_404(Student.objects.exclude(admission_draft__discarded=True), pk=pk)
    file = getattr(student, field)
    if not file:
        raise Http404
    try:
        stream = file.open('rb')
    except FileNotFoundError as error:
        raise Http404 from error
    extension = file.name.rsplit('.', 1)[-1]
    if field != 'photo':
        record_event(request.user, 'Print', student, after={'format': DOCUMENT_LABELS[field]})
    content_type = guess_type(file.name)[0] or 'application/octet-stream'
    inline = field == 'photo' or (
        request.GET.get('preview') == '1' and content_type in {'image/jpeg', 'image/png', 'image/webp', 'application/pdf'}
    )
    response = FileResponse(stream, as_attachment=not inline, filename=f'{field}.{extension}', content_type=content_type)
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response
