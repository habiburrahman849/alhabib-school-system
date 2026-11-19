from django.contrib import admin
from .models import UserProfile, SystemSettings, AuditLog, Notification, SavedReportTemplate

admin.site.register(UserProfile)
admin.site.register(SystemSettings)
admin.site.register(AuditLog)
admin.site.register(Notification)
admin.site.register(SavedReportTemplate)
