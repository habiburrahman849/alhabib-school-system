from decimal import Decimal

from django.db.models import Count, Q, Sum
from django.shortcuts import render

from academics.models import AcademicYear
from accounts.access import admin_required
from attendance.models import StaffAttendance
from exams.models import ExamResult
from fees.models import ReceiptItem
from staff.models import Staff


@admin_required
def comparison_charts(request):
    years = list(AcademicYear.objects.order_by('start_date', 'pk').values('id', 'year_name', 'start_date', 'end_date'))
    labels = [year['year_name'] for year in years]
    results = ExamResult.objects.values('exam__academic_year_id', 'enrollment__school_class__class_name').annotate(
        total=Count('pk'), passed=Count('pk', filter=Q(result_status=ExamResult.Status.PASS)))
    classes = {}
    year_indexes = {year['id']: index for index, year in enumerate(years)}
    for row in results:
        index = year_indexes.get(row['exam__academic_year_id'])
        if index is not None:
            values = classes.setdefault(row['enrollment__school_class__class_name'], [None] * len(years))
            values[index] = 100 * row['passed'] / row['total']
    collections = dict(ReceiptItem.objects.filter(receipt__is_cancelled=False, student_fee__is_cancelled=False)
                       .values_list('student_fee__enrollment__academic_year_id')
                       .annotate(total=Sum('amount_paid')))
    hours = []
    for year in years:
        totals = list(StaffAttendance.objects.filter(
            staff__staff_type=Staff.Type.TEACHER, attendance_date__range=(year['start_date'], year['end_date']),
            hours_worked__isnull=False,
        ).values('staff_id').annotate(total=Sum('hours_worked')).values_list('total', flat=True))
        hours.append(float(sum(totals, Decimal('0')) / len(totals)) if totals else None)
    charts = {
        'years': labels,
        'classes': classes,
        'collections': [float(collections.get(year['id'], Decimal('0'))) for year in years],
        'hours': hours,
    }
    return render(request, 'reports/charts.html', {'charts': charts})