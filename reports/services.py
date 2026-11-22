from django.db import transaction

from accounts.audit import record_event
from accounts.models import SavedReportTemplate


def save_template(user, report_name, filters):
    with transaction.atomic():
        saved = SavedReportTemplate.objects.create(user=user, report_name=report_name, filter_json=filters)
        record_event(user, 'Create', saved, after={'report_name': report_name, 'filter_json': filters})
        return saved


def delete_template(user, pk):
    from django.shortcuts import get_object_or_404

    with transaction.atomic():
        saved = get_object_or_404(SavedReportTemplate.objects.select_for_update(), pk=pk, user=user)
        record_event(user, 'Delete', saved, before={'report_name': saved.report_name, 'filter_json': saved.filter_json})
        saved.delete()