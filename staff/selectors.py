import re

from django.contrib.auth.models import User
from django.db.models import Q

from academics.models import Section

from .models import Staff, TeacherAssignment


def staff_records(search='', staff_type='', state=''):
    records = Staff.objects.select_related('user_profile__user')
    if search:
        records = records.filter(Q(full_name__icontains=search) | Q(cnic__icontains=search)
                                 | Q(phone__icontains=search) | Q(staff_code__icontains=search))
    if staff_type in Staff.Type.values:
        records = records.filter(staff_type=staff_type)
    if state == 'Draft':
        records = records.filter(Q(status=Staff.Status.DRAFT) | Q(wizard__isnull=False))
    else:
        records = records.exclude(status=Staff.Status.DRAFT)
        if state in {Staff.Status.ACTIVE, Staff.Status.INACTIVE}:
            records = records.filter(status=state)
    return records


def duplicate_cnic(cnic, staff=None):
    return Staff.objects.filter(cnic=cnic).exclude(pk=staff.pk if staff else None).first() if cnic else None


def username_in_use(username):
    return User.objects.filter(username__iexact=username).exists()


def next_staff_code(year, using='default'):
    codes = Staff.objects.using(using).filter(staff_code__endswith=f'-{year}').values_list('staff_code', flat=True)
    pattern = re.compile(rf'STF-([0-9]+)-{year}')
    sequence = max((int(match[1]) for code in codes if (match := pattern.fullmatch(code))), default=0)
    return f'STF-{sequence + 1:03d}-{year}'


def teacher_staff(user):
    return staff_records(staff_type=Staff.Type.TEACHER).filter(user_profile__user=user).first()


def available_teacher_accounts():
    return User.objects.filter(is_active=True, profile__staff__isnull=True).filter(
        Q(profile__role='Teacher') | Q(profile__isnull=True, is_superuser=False)
    ).order_by('username')


def active_teachers():
    return Staff.objects.filter(staff_type=Staff.Type.TEACHER, is_active=True)


def assignment_records(staff=None, year=None):
    records = TeacherAssignment.objects.select_related('staff', 'school_class', 'section', 'subject', 'academic_year')
    if staff is not None:
        records = records.filter(staff=staff)
    if year is not None:
        records = records.filter(academic_year=year)
    return records.order_by('-academic_year__start_date', 'school_class__display_order',
                            'section__section_name', 'subject__subject_name', 'staff__full_name', 'pk')


def section_records():
    return Section.objects.select_related('school_class', 'head_teacher').order_by(
        'school_class__display_order', 'school_class__class_name', 'section_name', 'pk',
    )
