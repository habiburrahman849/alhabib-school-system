from django.contrib import admin
from .models import AcademicYear, SchoolClass, Section, Subject, ClassSubject

admin.site.register(AcademicYear)
admin.site.register(SchoolClass)
admin.site.register(Section)
admin.site.register(Subject)
admin.site.register(ClassSubject)
