from django.core.paginator import Paginator
from django.shortcuts import render
from django.urls import reverse


ADMIN_TABS = (
    ('Exams & Schedule', 'exams:index'), ('Results & Rankings', 'exams:results'),
    ('Weekly Tests', 'exams:weekly'), ('Weekly Leaderboard', 'exams:leaderboard'),
    ('Teacher Rankings', 'exams:teacher_rankings'), ('Grading Scale', 'exams:grades'),
)
TEACHER_TABS = (('My Marks', 'exams:my_marks'), ('My Weekly Tests', 'exams:my_weekly'))


def context(title, active, *, teacher=False):
    return {
        'section': 'Weekly Tests & Marks' if teacher else 'Exams & Documents', 'page_title': title,
        'exam_tabs': [{'label': label, 'url': reverse(route), 'active': route == active}
                      for label, route in (TEACHER_TABS if teacher else ADMIN_TABS)],
    }


def page_for(request, records):
    return Paginator(records, 25).get_page(request.GET.get('page'))


def bind_error(form, error):
    field = error.field if error.field in form.fields else None
    form.add_error(field, str(error))


def render_form(request, title, active, form, back, *, label='Save', description=''):
    return render(request, 'exams/form.html', {
        **context(title, active), 'form': form, 'back_url': back, 'submit_label': label, 'description': description,
    })
