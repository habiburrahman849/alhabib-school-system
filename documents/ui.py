from django.core.paginator import Paginator
from django.shortcuts import render
from django.urls import reverse


DOCUMENT_TABS = (
    ('Issue Documents & Override', 'documents:index'), ('Document Issue Log', 'documents:log'),
    ('Discipline & Fines', 'documents:discipline'), ('Promotion Wizard', 'documents:promotions'),
    ('Exit / Migration Log', 'documents:exits'),
)


def context(title, active, *, teacher=False):
    return {
        'section': 'Discipline' if teacher else 'Exams & Documents', 'page_title': title,
        'document_tabs': [] if teacher else [
            {'label': name, 'url': reverse(route), 'active': active == route} for name, route in DOCUMENT_TABS
        ],
    }


def page_for(request, records):
    return Paginator(records, 25).get_page(request.GET.get('page'))


def bind_error(form, error):
    field = error.field if error.field in form.fields else None
    form.add_error(field, str(error))


def render_form(request, title, active, **kwargs):
    teacher = kwargs.pop('teacher', False)
    return render(request, 'documents/form.html', {**context(title, active, teacher=teacher), **kwargs})
