from io import BytesIO
import re

from django.core.paginator import Paginator
from django.http import Http404, HttpResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from accounts.access import admin_required
from accounts.models import SavedReportTemplate

from . import catalog  # Register the built-in reports.
from .forms import FilterForm
from .engine import dataframe
from .registry import registry
from . import services


def get_report(key):
    try:
        return registry[key]
    except KeyError:
        raise Http404('Unknown report')


def serialise_filters(form):
    return {key: str(getattr(value, 'pk', value)) for key, value in form.cleaned_data.items() if value not in (None, '')}


@admin_required
@require_GET
def index(request):
    return render(request, 'reports/index.html', {'reports': registry.values(), 'saved': SavedReportTemplate.objects.filter(user=request.user).order_by('-created_at')})


@admin_required
@require_GET
def report(request, key):
    definition = get_report(key)
    form = FilterForm(definition, request.GET)
    rows = []
    page = None
    output = request.GET.get('output', 'preview')
    if output not in ('preview', 'print', 'excel'):
        raise Http404
    columns = definition.columns
    if form.is_valid():
        frame = dataframe(key, form.cleaned_data)
        columns = frame.columns.tolist()
        if output == 'excel':
            def safe_excel(value):
                if isinstance(value, str):
                    value = re.sub(r'[\x00-\x08\x0b-\x0c\x0e-\x1f]', '', value)
                    if value.lstrip().startswith(('=', '+', '-', '@')):
                        value = "'" + value
                return value

            safe_frame = frame.map(safe_excel)
            safe_frame.columns = [safe_excel(column) for column in frame.columns]
            stream = BytesIO()
            safe_frame.to_excel(stream, index=False, sheet_name='Report', engine='openpyxl')
            response = HttpResponse(stream.getvalue(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            response['Content-Disposition'] = f'attachment; filename="{definition.key}.xlsx"'
            return response
        data = list(frame.itertuples(index=False, name=None))
        if output == 'print':
            rows = data
        else:
            page = Paginator(data, 25).get_page(request.GET.get('page'))
            rows = page.object_list
    return render(request, 'reports/report.html', {'report': definition, 'form': form, 'columns': columns, 'rows': rows, 'page': page, 'output': output})


@admin_required
@require_POST
def save_template(request, key):
    definition = get_report(key)
    form = FilterForm(definition, request.POST)
    if not form.is_valid():
        return render(request, 'reports/report.html', {'report': definition, 'form': form, 'rows': [], 'output': 'preview'}, status=400)
    services.save_template(request.user, key, serialise_filters(form))
    return redirect('reports:index')


@admin_required
@require_GET
def use_template(request, pk):
    saved = get_object_or_404(SavedReportTemplate, pk=pk, user=request.user)
    get_report(saved.report_name)
    params = QueryDict('', mutable=True)
    params.update(saved.filter_json)
    return redirect(reverse('reports:report', args=[saved.report_name]) + '?' + params.urlencode())


@admin_required
@require_POST
def delete_template(request, pk):
    services.delete_template(request.user, pk)
    return redirect('reports:index')
