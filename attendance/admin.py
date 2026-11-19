from django.contrib import admin

from staff.admin import ReadOnlyRecord

from .models import Holiday, StaffAttendance

admin.site.register(Holiday, ReadOnlyRecord)
admin.site.register(StaffAttendance, ReadOnlyRecord)
