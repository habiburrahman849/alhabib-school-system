from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import User

from .models import AuditLog, Notification, SavedReportTemplate, SystemSettings, UserProfile


class SchoolUserAdmin(UserAdmin):
    def has_delete_permission(self, request, obj=None):
        return False


admin.site.unregister(User)
admin.site.register(User, SchoolUserAdmin)

admin.site.register(UserProfile)
admin.site.register(SystemSettings)
admin.site.register(AuditLog)
admin.site.register(Notification)
admin.site.register(SavedReportTemplate)
