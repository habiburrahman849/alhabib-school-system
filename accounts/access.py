from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.urls import reverse

from .models import UserProfile


def school_role(user):
    profile = getattr(user, 'profile', None)
    if profile is not None:
        return profile.role
    return 'Admin' if user.is_superuser else 'Teacher'


def ensure_profile(user):
    return UserProfile.objects.get_or_create(
        user=user, defaults={'role': school_role(user)}
    )


def role_required(role):
    def decorate(view):
        @wraps(view)
        def protected(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if school_role(request.user) != role:
                raise PermissionDenied
            return view(request, *args, **kwargs)
        return protected
    return decorate


admin_required = role_required('Admin')
teacher_required = role_required('Teacher')
staff_required = role_required('Staff')


class PasswordChangeRequiredMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view, view_args, view_kwargs):
        if not request.user.is_authenticated:
            return None
        profile = getattr(request.user, 'profile', None)
        match = request.resolver_match
        admin_only = (
            match.app_name in {'fees', 'finance'}
            or (match.app_name == 'documents' and match.url_name != 'propose')
            or match.view_name == 'students:record_exit'
        )
        if admin_only and school_role(request.user) != 'Admin':
            raise PermissionDenied
        if profile and profile.must_change_password and request.path_info not in {
            reverse('accounts:password_change'), reverse('logout'),
        }:
            return redirect('accounts:password_change')
        if profile and profile.role == 'Staff' and request.resolver_match.view_name not in {
            'school_login', 'logout', 'accounts:dashboard', 'accounts:password_change', 'staff:portal',
            'accounts:notifications', 'accounts:mark_read',
        }:
            raise PermissionDenied
        return None
