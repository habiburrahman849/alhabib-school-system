import unicodedata

from django.contrib import messages
from django.contrib.auth import authenticate, login, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from academics.models import AcademicYear, ClassSubject, SchoolClass, Section, Subject

from .access import admin_required, ensure_profile, school_role, teacher_required
from .audit import record_event, snapshot
from .defaults import SYSTEM_DEFAULTS
from .forms import LoginForm, ResetPasswordForm, SchoolPasswordChangeForm, SchoolUserForm, SettingForm
from .models import AuditLog, Notification, SystemSettings, UserProfile
from .selectors import accountant_dashboard_data, principal_dashboard_data, teacher_dashboard_data


LOGIN_LIMIT = 5
USER_FIELDS = ('username', 'first_name', 'last_name', 'is_active')


def school_login(request):
    if request.user.is_authenticated:
        return redirect('accounts:dashboard')
    form = LoginForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        username = unicodedata.normalize('NFKC', form.cleaned_data['username'])
        password = form.cleaned_data['password']
        with transaction.atomic():
            user = User.objects.select_for_update().filter(username=username).first()
            if user is None:
                authenticate(request, username=username, password=password)
                form.add_error(None, 'The username or password is incorrect.')
            else:
                profile, created = ensure_profile(user)
                if created:
                    record_event(None, 'Create', profile, after={'role': profile.role, 'username': user.username})
                if not user.is_active:
                    if profile.failed_login_count >= LOGIN_LIMIT:
                        form.add_error(None, 'This account is locked after five failed attempts. Contact an administrator.')
                    else:
                        form.add_error(None, 'This account is inactive. Contact an administrator.')
                elif (authenticated := authenticate(request, username=username, password=password)) is None:
                    before = profile.failed_login_count
                    profile.failed_login_count += 1
                    profile.save(update_fields=['failed_login_count', 'updated_at'])
                    record_event(None, 'Update', profile, before={'failed_login_count': before},
                                 after={'failed_login_count': profile.failed_login_count, 'username': user.username})
                    if profile.failed_login_count >= LOGIN_LIMIT:
                        user.is_active = False
                        user.save(update_fields=['is_active'])
                        record_event(None, 'Update', user, before={'is_active': True},
                                     after={'is_active': False, 'reason': 'Failed login limit'})
                        form.add_error(None, 'This account is locked after five failed attempts. Contact an administrator.')
                    else:
                        form.add_error(None, 'The username or password is incorrect.')
                else:
                    if profile.failed_login_count:
                        before = profile.failed_login_count
                        profile.failed_login_count = 0
                        profile.save(update_fields=['failed_login_count', 'updated_at'])
                        record_event(user, 'Update', profile, before={'failed_login_count': before},
                                     after={'failed_login_count': 0})
                    login(request, authenticated)
                    record_event(user, 'Login', user, after={'username': user.username})
                    if profile.must_change_password:
                        return redirect('accounts:password_change')
                    return redirect('accounts:dashboard')
    return render(request, 'accounts/login.html', {'form': form})


@login_required
def password_change(request):
    with transaction.atomic():
        users = User.objects
        if request.method == 'POST':
            users = users.select_for_update()
        user = get_object_or_404(users, pk=request.user.pk, is_active=True)
        profile = getattr(user, 'profile', None)
        form = SchoolPasswordChangeForm(user, request.POST if request.method == 'POST' else None)
        if request.method == 'POST' and form.is_valid():
            form.save()
            if profile and profile.must_change_password:
                profile.must_change_password = False
                profile.save(update_fields=['must_change_password', 'updated_at'])
                record_event(user, 'Update', profile, before={'must_change_password': True},
                             after={'must_change_password': False})
            record_event(user, 'Update', user, after={'password_changed': True})
            update_session_auth_hash(request, user)
            messages.success(request, 'Your password was changed.')
            return redirect('accounts:dashboard')
    return render(request, 'accounts/password_change.html', {'form': form})


@login_required
def dashboard(request):
    role = school_role(request.user)
    if role == 'Staff':
        return redirect('staff:portal')
    return redirect('accounts:principal' if role == 'Admin' else 'accounts:teacher_dashboard')


def overview(request, page_title, stats, next_steps, dashboard_name, **details):
    return render(request, 'accounts/dashboard.html', {
        'page_title': page_title, 'section': 'Dashboards' if dashboard_name != 'teacher' else '',
        'stats': stats, 'next_steps': next_steps, 'dashboard_name': dashboard_name,
        **details,
    })


@admin_required
def principal(request):
    current_year = AcademicYear.objects.filter(is_current=True).first()
    details = principal_dashboard_data(current_year)
    return overview(request, 'Principal Overview', [
        ('Active students', details['active_students']),
        ('Active staff', details['active_staff']),
        ('Active sections', Section.objects.filter(is_active=True, school_class__is_active=True).count()),
        ('Proposed discipline cases', details['proposed_count']),
    ], [
        ('Academic Years', 'Manage the school calendar.', reverse('academics:list', args=['years'])),
        ('Users & Roles', 'Create accounts and manage access.', reverse('accounts:users')),
        ('Audit Log', 'Review recent activity.', reverse('accounts:audit_log')),
    ], 'principal', **details)


@admin_required
def accountant(request):
    details = accountant_dashboard_data()
    stats = [
        ('Collected today', f'PKR {details["today_collected"]:,.2f}'),
        ('Collected this month', f'PKR {details["monthly_collected"]:,.2f}'),
        ('Overdue students', details['overdue_count']),
        ('Overdue amount', f'PKR {details["overdue_total"]:,.2f}'),
    ]
    stats.append(('Outstanding fees', f'PKR {details["outstanding_total"]:,.2f}'))
    return overview(request, 'Accountant Overview', stats, [
        ('System Settings', 'Review fees and school policies.', reverse('accounts:settings')),
        ('Fees & Finance', 'Review cash and bank activity.', reverse('finance:ledger')),
    ], 'accountant', **details)


@teacher_required
def teacher_dashboard(request):
    from attendance.selectors import teacher_attendance_context

    current_year = AcademicYear.objects.filter(is_current=True).first()
    attendance = teacher_attendance_context(request.user)
    attendance['attendance_entries'] = attendance.pop('teacher_history')[:5]
    details = teacher_dashboard_data(attendance['teacher_record'], current_year)
    return overview(request, 'My Dashboard', [
        ('Current academic year', current_year.year_name if current_year else 'Not set'),
        ('Unread notifications', request.user.notifications.filter(is_read=False).count()),
        ('Assigned subjects this session', details['assignment_count']),
        ('Weekly tests due this session', details['tests_due']),
        ('Marks pending', details['marks_pending']),
        ('Monthly teacher rank', details['teacher_rank'].rank if details['teacher_rank'] else 'Not calculated'),
    ], [
        ('Attendance', 'Check In / Check Out', reverse('attendance:mine')),
        ('Academics', 'My Classes', reverse('staff:my_assignments')),
        ('Weekly Tests & Marks', 'Enter marks for your assigned classes.', reverse('exams:my_marks')),
        ('Notifications', 'Read your school announcements.', reverse('accounts:notifications')),
    ], 'teacher', **attendance, **details)


@admin_required
def users(request):
    query = request.GET.get('q', '').strip()
    records = User.objects.select_related('profile').order_by('username')
    if query:
        records = records.filter(Q(username__icontains=query) | Q(first_name__icontains=query)
                                 | Q(last_name__icontains=query))
    page = Paginator(records, 25).get_page(request.GET.get('page'))
    return render(request, 'accounts/users.html', {
        'section': 'System & Security', 'page_title': 'Users & Roles',
        'page': page, 'query': query,
        'user_rows': [(user, school_role(user)) for user in page],
    })


def system_form(request, title, form, back_url, description=''):
    return render(request, 'school/form.html', {
        'section': 'System & Security', 'page_title': title, 'form': form,
        'back_url': back_url, 'description': description,
    })


@admin_required
def create_user(request):
    form = SchoolUserForm(request.POST if request.method == 'POST' else None)
    if request.method == 'POST' and form.is_valid():
        try:
            with transaction.atomic():
                user = form.save()
                profile = UserProfile.objects.create(
                    user=user, role=form.cleaned_data['role'], must_change_password=True,
                )
                record_event(request.user, 'Create', user, after=snapshot(user, USER_FIELDS))
                record_event(request.user, 'Create', profile,
                             after=snapshot(profile, ('role', 'must_change_password')))
        except IntegrityError:
            if not User.objects.filter(username=form.cleaned_data['username']).exists():
                raise
            form.add_error('username', 'This username is already in use.')
        else:
            messages.success(request, f'{user.username} was created.')
            return redirect('accounts:users')
    return system_form(request, 'Create user', form, reverse('accounts:users'),
                       'The user will choose a new password at their first sign-in.')


def lock_user_for_admin(request, pk):
    locked = {
        user.pk: user for user in User.objects.select_for_update()
        .filter(pk__in=[request.user.pk, pk]).order_by('pk')
    }
    actor = locked.get(request.user.pk)
    if not actor or not actor.is_active or school_role(actor) != 'Admin':
        raise PermissionDenied
    if pk not in locked:
        raise Http404
    return locked[pk]


@admin_required
def reset_password(request, pk):
    with transaction.atomic():
        user = lock_user_for_admin(request, pk) if request.method == 'POST' else get_object_or_404(User, pk=pk)
        form = ResetPasswordForm(user, request.POST if request.method == 'POST' else None)
        if request.method == 'POST' and form.is_valid():
            user.set_password(form.cleaned_data['password'])
            user.save(update_fields=['password'])
            profile, created = ensure_profile(user)
            fields = ('role', 'must_change_password')
            before = None if created else snapshot(profile, fields)
            profile.must_change_password = True
            profile.save(update_fields=['must_change_password', 'updated_at'])
            record_event(request.user, 'Update', user, after={'password_reset': True})
            record_event(request.user, 'Create' if created else 'Update', profile,
                         before=before, after=snapshot(profile, fields))
            messages.success(request, f'The password for {user.username} was reset.')
            return redirect('accounts:users')
    return system_form(request, f'Reset password for {user.username}', form, reverse('accounts:users'),
                       'The user will choose a new password at their next sign-in.')


@admin_required
@require_POST
def set_user_active(request, pk):
    action = request.POST.get('active')
    if action not in {'true', 'false'}:
        raise Http404
    active = action == 'true'
    if pk == request.user.pk and not active:
        messages.error(request, 'You cannot deactivate your own account.')
        return redirect('accounts:users')
    with transaction.atomic():
        user = lock_user_for_admin(request, pk)
        if user.is_active != active:
            user.is_active = active
            user.save(update_fields=['is_active'])
            record_event(request.user, 'Update', user, before={'is_active': not active},
                         after={'is_active': active})
        profile = getattr(user, 'profile', None)
        if active and profile and profile.failed_login_count:
            before = profile.failed_login_count
            profile.failed_login_count = 0
            profile.save(update_fields=['failed_login_count', 'updated_at'])
            record_event(request.user, 'Update', profile, before={'failed_login_count': before},
                         after={'failed_login_count': 0})
    messages.success(request, f'{user.username} is now {"active" if active else "inactive"}.')
    return redirect('accounts:users')


@admin_required
def system_settings(request):
    existing = SystemSettings.objects.in_bulk()
    rows = [(key, description, existing.get(key)) for key, (_, description) in SYSTEM_DEFAULTS.items()]
    return render(request, 'accounts/settings.html', {
        'section': 'System & Security', 'page_title': 'System Settings', 'rows': rows,
    })


@admin_required
def edit_setting(request, key):
    if key not in SYSTEM_DEFAULTS:
        raise Http404
    is_post = request.method == 'POST'
    with transaction.atomic():
        records = SystemSettings.objects.select_for_update() if is_post else SystemSettings.objects
        existing = records.filter(pk=key).first()
        form = SettingForm(key, existing, request.POST if is_post else None)
        if is_post and form.is_valid():
            value = str(form.cleaned_data['value'])
            setting, created = SystemSettings.objects.get_or_create(
                setting_key=key, defaults={'setting_value': value, 'description': SYSTEM_DEFAULTS[key][1]},
            )
            if not created and existing is None:
                setting = records.get(pk=key)
            before = setting.setting_value
            if not created and value != before:
                setting.setting_value = value
                setting.save(update_fields=['setting_value', 'updated_at'])
                record_event(request.user, 'Update', setting, before={'value': before}, after={'value': value})
            elif created:
                record_event(request.user, 'Create', setting, after={'value': value})
            messages.success(request, f'{key} was saved.')
            return redirect('accounts:settings')
    return system_form(request, f'Edit {key}', form, reverse('accounts:settings'))


@admin_required
def audit_log(request):
    query = request.GET.get('q', '').strip()
    action = request.GET.get('action', '')
    entries = AuditLog.objects.select_related('user').order_by('-action_time', '-pk')
    if query:
        entries = entries.filter(Q(user__username__icontains=query) | Q(table_name__icontains=query)
                                 | Q(record_id__icontains=query) | Q(old_value__icontains=query)
                                 | Q(new_value__icontains=query))
    if action in dict(AuditLog.ACTION_CHOICES):
        entries = entries.filter(action=action)
    return render(request, 'accounts/audit.html', {
        'section': 'System & Security', 'page_title': 'Audit Log',
        'page': Paginator(entries, 30).get_page(request.GET.get('page')),
        'query': query, 'action': action, 'actions': AuditLog.ACTION_CHOICES,
    })


@login_required
def notifications(request):
    entries = request.user.notifications.order_by('-created_at', '-pk')
    return render(request, 'accounts/notifications.html', {
        'page_title': 'Notifications',
        'page': Paginator(entries, 25).get_page(request.GET.get('page')),
    })


@login_required
@require_POST
def mark_read(request, pk):
    with transaction.atomic():
        notification = get_object_or_404(Notification.objects.select_for_update(), pk=pk, to_user=request.user)
        if not notification.is_read:
            notification.is_read = True
            notification.save(update_fields=['is_read'])
            record_event(request.user, 'Update', notification, before={'is_read': False}, after={'is_read': True})
    return redirect('accounts:notifications')


ADMIN_PLACEHOLDERS = {
}
TEACHER_PLACEHOLDERS = {
    'attendance': ('Attendance', 'Phase 3', 'Check In / Check Out will appear here.'),
    'academics': ('Academics', 'Phase 3', 'My Classes & Timetable will appear here.'),
}


def placeholder(request, key, pages):
    if key not in pages:
        raise Http404
    title, phase, description = pages[key]
    return render(request, 'school/placeholder.html', {
        'page_title': title, 'phase': phase, 'description': description,
    })


@admin_required
def admin_placeholder(request, key):
    if key == 'students':
        return redirect('students:directory')
    if key == 'staff':
        return redirect('staff:directory')
    if key == 'finance':
        return redirect('fees:collect')
    if key == 'exams':
        return redirect('exams:index')
    if key == 'documents':
        return redirect('documents:index')
    return placeholder(request, key, ADMIN_PLACEHOLDERS)


@teacher_required
def teacher_placeholder(request, key):
    if key == 'attendance':
        return redirect('attendance:mine')
    if key == 'academics':
        return redirect('staff:my_assignments')
    if key == 'marks':
        return redirect('exams:my_marks')
    return placeholder(request, key, TEACHER_PLACEHOLDERS)


def forbidden(request, exception):
    return render(request, '403.html', {'page_title': 'Access denied'}, status=403)
