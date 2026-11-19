from django.contrib.admin import AdminSite
from django.contrib.admin.apps import AdminConfig
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect

class SchoolAdminSite(AdminSite):
    def has_permission(self, request):
        from .access import school_role

        if request.user.is_authenticated and school_role(request.user) != 'Admin':
            raise PermissionDenied
        return super().has_permission(request)

    def login(self, request, extra_context=None):
        return redirect('school_login')


class SchoolAdminConfig(AdminConfig):
    default_site = 'accounts.admin_site.SchoolAdminSite'
