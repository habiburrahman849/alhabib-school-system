from mimetypes import guess_type
from pathlib import Path

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from accounts.access import admin_required, school_role
from exams.selectors import results
from fees.forms import SearchForm
from fees.selectors import enrollments
from fees.services import DOCUMENT_CHARGES, configured_document_fee, student_dues
from finance.exceptions import FinanceError

from .exceptions import DocumentError, DocumentFeePending
from .forms import ApprovalForm, CaseFilter, CaseForm, CaseReviewForm, ExitFilter, HistoryFilter, IssueForm, PromotionFilter
from .models import DisciplineCase, DocumentLog, Promotion
from .selectors import (
    active_sections, discipline_cases, document_logs, final_exams, issue_students, next_class, next_year,
    promotion_candidates, promotion_minimum, promotions, student_exits,
)
from .services import (
    DUES_GATED, approve_promotion, issue_document, propose_discipline_case, review_discipline_case,
    suggest_promotion, verify_discipline_case,
)
from .ui import bind_error, context, page_for, render_form


def filter_data(form):
    return form.cleaned_data if form.is_valid() else {}


@admin_required
@require_GET
def index(request):
    search = SearchForm(request.GET or None)
    return render(request, 'documents/index.html', {
        **context('Issue Documents & Override', 'documents:index'),
        'search': search, 'page': page_for(request, issue_students(filter_data(search).get('q', ''))),
    })


@admin_required
@never_cache
@require_http_methods(['GET', 'POST'])
def issue(request, pk):
    student = get_object_or_404(issue_students(), pk=pk)
    pending = None
    doc_type = request.GET.get('document_type', DocumentLog.Type.STUDENT_CARD)
    form = IssueForm(
        request.POST if request.method == 'POST' else None, request.FILES if request.method == 'POST' else None,
        student=student, initial={'document_type': doc_type, 'exit_entry': request.GET.get('exit')},
    )
    if request.method == 'POST' and form.is_valid():
        submitted = form.cleaned_data.copy()
        try:
            log = issue_document(student, submitted.pop('document_type'), request.user, **submitted)
        except DocumentFeePending as error:
            pending = error
        except (DocumentError, FinanceError) as error:
            bind_error(form, error)
        else:
            messages.success(request, 'Document is ready to print.')
            return redirect('documents:print', pk=log.pk)
    return render(request, 'documents/issue.html', {
        **context('Issue Student Document', 'documents:index'), 'student': student, 'form': form, 'pending': pending,
        'dues': student_dues(student.pk), 'gated_types': list(DUES_GATED),
        'charges': [(label, configured_document_fee(value)) for value, label in DocumentLog.Type.choices if value in DOCUMENT_CHARGES],
        'back_url': reverse('documents:index'),
    })


@admin_required
@require_GET
def log_list(request):
    form = HistoryFilter(request.GET or None)
    data = filter_data(form)
    records = document_logs()
    if data.get('q'):
        records = records.filter(student__in=issue_students(data['q']))
    if data.get('document_type'):
        records = records.filter(document_type=data['document_type'])
    if data.get('overridden'):
        no_permission = Q(override_file__isnull=True) | Q(override_file='')
        records = records.exclude(no_permission) if data['overridden'] == 'yes' else records.filter(no_permission)
    if data.get('start'):
        records = records.filter(issue_date__gte=data['start'])
    if data.get('end'):
        records = records.filter(issue_date__lte=data['end'])
    return render(request, 'documents/log.html', {
        **context('Document Issue Log', 'documents:log'), 'filters': form, 'page': page_for(request, records),
    })


@admin_required
@never_cache
@require_GET
def print_document(request, pk):
    log = get_object_or_404(document_logs(), pk=pk)
    return render(request, 'documents/print.html', {
        'page_title': log.get_document_type_display(), 'log': log, 'data': log.print_data,
    })


@admin_required
@never_cache
@require_GET
def download_permission(request, pk):
    log = get_object_or_404(document_logs(), pk=pk)
    if not log.override_file:
        raise Http404
    try:
        stream = log.override_file.open('rb')
    except FileNotFoundError as error:
        raise Http404 from error
    name = f'principal-permission-{log.pk}{Path(log.override_file.name).suffix}'
    response = FileResponse(stream, as_attachment=True, filename=name,
                            content_type=guess_type(name)[0] or 'application/octet-stream')
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@admin_required
@require_GET
def discipline(request):
    form = CaseFilter(request.GET or None)
    data = filter_data(form)
    records = discipline_cases()
    if data.get('status'):
        records = records.filter(status=data['status'])
    if data.get('q'):
        records = records.filter(enrollment__student__in=issue_students(data['q']))
    return render(request, 'documents/discipline.html', {
        **context('Discipline & Fines', 'documents:discipline'), 'filters': form, 'page': page_for(request, records),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def propose(request):
    role = school_role(request.user)
    if role not in ('Admin', 'Teacher'):
        raise PermissionDenied
    admin = role == 'Admin'
    form = CaseForm(request.POST if request.method == 'POST' else None, user=request.user, is_admin=admin)
    if request.method == 'POST':
        selected = request.POST.get('enrollment', '')
        if not admin and selected.isascii() and selected.isdigit() and len(selected) <= 18:
            if not form.fields['enrollment'].queryset.filter(pk=selected).exists():
                raise PermissionDenied
        if form.is_valid():
            try:
                propose_discipline_case(**form.cleaned_data, user=request.user)
            except (DocumentError, FinanceError) as error:
                bind_error(form, error)
            else:
                messages.success(request, 'Discipline case verified.' if admin else 'Case submitted for Admin verification.')
                return redirect('documents:discipline' if admin else 'documents:propose')
    return render_form(request, 'Add Discipline Case' if admin else 'Propose Discipline Case', 'documents:discipline',
                       form=form, teacher=not admin, submit_label='Add verified case' if admin else 'Submit proposal',
                       back_url=reverse('documents:discipline' if admin else 'accounts:teacher_dashboard'))


@admin_required
@require_http_methods(['GET', 'POST'])
def review(request, pk):
    case = get_object_or_404(discipline_cases(), pk=pk)
    form = CaseReviewForm(request.POST if request.method == 'POST' else None, case=case)
    can_review = case.status in (DisciplineCase.Status.PROPOSED, DisciplineCase.Status.VERIFIED)
    if request.method == 'POST' and can_review and form.is_valid():
        data = form.cleaned_data
        try:
            if data['action'] == 'verify':
                verify_discipline_case(case, request.user, fine_amount=data['fine_amount'], action_taken=data['action_taken'])
            else:
                decision = DisciplineCase.Status.REJECTED if data['action'] == 'reject' else DisciplineCase.Status.RESOLVED
                review_discipline_case(case, request.user, decision, data['action_taken'])
        except (DocumentError, FinanceError) as error:
            bind_error(form, error)
        else:
            messages.success(request, 'Discipline decision recorded.')
            return redirect('documents:case', pk=pk)
    return render(request, 'documents/case.html', {
        **context('Discipline Case', 'documents:discipline'), 'case': case, 'form': form,
        'can_review': can_review, 'back_url': reverse('documents:discipline'),
    })


def suggested_destination(enrollment, decision):
    if decision == Promotion.Decision.DETAINED:
        return enrollment.school_class, enrollment.section
    destination = next_class(enrollment.school_class)
    if not destination:
        return None, None
    available = active_sections(destination)
    return destination, available.filter(section_name=enrollment.section.section_name).first() or available.first()


@admin_required
@require_GET
def promotion_list(request):
    form = PromotionFilter(request.GET or None)
    data = filter_data(form)
    candidates = []
    next_academic_year = None
    page = None
    if data:
        page = page_for(request, promotion_candidates(data['year'], data['school_class']))
        next_academic_year = next_year(data['year'])
        ids = [row.pk for row in page]
        score_by_id = {row.enrollment_id: row for row in results().filter(enrollment_id__in=ids, exam=data['exam'])}
        by_enrollment = {row.from_enrollment_id: row for row in promotions().filter(from_enrollment_id__in=ids)}
        minimum = promotion_minimum()
        for entry in page:
            result = score_by_id.get(entry.pk)
            suggestion = suggest_promotion(entry, data['exam'], result=result, minimum=minimum)
            destination, section = suggested_destination(entry, suggestion)
            candidates.append((entry, result, suggestion, destination, section, by_enrollment.get(entry.pk)))
    return render(request, 'documents/promotions.html', {
        **context('Promotion Wizard', 'documents:promotions'), 'filters': form, 'page': page, 'candidates': candidates,
        'exam': data.get('exam'), 'next_academic_year': next_academic_year, 'recent': promotions()[:10],
    })


@admin_required
@require_http_methods(['GET', 'POST'])
def approve(request, pk):
    enrollment = get_object_or_404(enrollments(), pk=pk)
    choice = request.GET.get('exam', '')
    exam = final_exams(enrollment.academic_year).filter(pk=choice).first() if choice.isascii() and choice.isdigit() and len(choice) <= 18 else None
    decision = suggest_promotion(enrollment, exam)
    school_class, section = suggested_destination(enrollment, decision)
    form = ApprovalForm(request.POST if request.method == 'POST' else None, enrollment=enrollment,
                        initial={'exam': exam, 'decision': decision, 'to_class': school_class, 'to_section': section})
    if request.method == 'POST' and form.is_valid():
        try:
            promotion = approve_promotion(enrollment, **form.cleaned_data, user=request.user)
        except DocumentError as error:
            bind_error(form, error)
        else:
            messages.success(request, f'Decision recorded. Next-year roll number {promotion.to_enrollment.roll_no}.')
            url = reverse('documents:promotions')
            if promotion.based_on_exam_id:
                url += f'?year={enrollment.academic_year_id}&school_class={enrollment.school_class_id}&exam={promotion.based_on_exam_id}'
            return redirect(url)
    return render_form(request, 'Approve Promotion Decision', 'documents:promotions', form=form,
                       back_url=reverse('documents:promotions'), description=enrollment.student.full_name,
                       submit_label='Approve decision', placement=True)


@admin_required
@require_GET
def exits(request):
    form = ExitFilter(request.GET or None)
    data = filter_data(form)
    records = student_exits()
    if data.get('exit_type'):
        records = records.filter(exit_type=data['exit_type'])
    if data.get('q'):
        records = records.filter(student__in=issue_students(data['q']))
    return render(request, 'documents/exits.html', {
        **context('Exit / Migration Log', 'documents:exits'), 'filters': form, 'page': page_for(request, records),
    })
