from django.contrib import admin
from django.urls import reverse
from django.utils.html import format_html

from .models import (
    ADMISSION_DOCUMENT_FIELDS, AdmissionFeePlan, Guardian, GuardianInteraction, SectionStaffAssignment,
    Student, StudentEnrollment, StudentExit, StudentSibling,
)


class StudentRecordsAdmin(admin.ModelAdmin):
    """Use the portal to write records so validation and audit logging run together."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Student)
class StudentAdmin(StudentRecordsAdmin):
    list_display = ('registration_no', 'first_name', 'last_name', 'guardian', 'status')
    list_select_related = ('guardian',)
    list_filter = ('status', 'gender')
    search_fields = ('registration_no', 'first_name', 'last_name', 'father_name')
    exclude = ('photo', 'character_certificate_file', *ADMISSION_DOCUMENT_FIELDS)
    readonly_fields = ('view_photo',)

    @admin.display(description='Photo')
    def view_photo(self, student):
        if student.photo and student.status != Student.Status.DRAFT:
            return format_html('<a href="{}">Open photo</a>', reverse('students:photo', args=[student.pk]))
        return '—'


@admin.register(Guardian)
class GuardianAdmin(StudentRecordsAdmin):
    list_display = ('full_name', 'cnic', 'phone', 'relation')
    search_fields = ('full_name', 'cnic', 'phone')


@admin.register(GuardianInteraction)
class GuardianInteractionAdmin(StudentRecordsAdmin):
    list_display = ('guardian', 'student', 'interaction_type', 'interaction_date', 'status')
    list_select_related = ('guardian', 'student')
    list_filter = ('interaction_type', 'status')


@admin.register(StudentEnrollment)
class StudentEnrollmentAdmin(StudentRecordsAdmin):
    list_display = ('student', 'academic_year', 'school_class', 'section', 'roll_no', 'result')
    list_select_related = ('student', 'academic_year', 'school_class', 'section', 'section__school_class')
    list_filter = ('academic_year', 'school_class', 'result')


@admin.register(StudentSibling)
class StudentSiblingAdmin(StudentRecordsAdmin):
    list_display = ('student', 'sibling_student', 'created_at')
    list_select_related = ('student', 'sibling_student')


admin.site.register(StudentExit, StudentRecordsAdmin)
admin.site.register(SectionStaffAssignment, StudentRecordsAdmin)
admin.site.register(AdmissionFeePlan, StudentRecordsAdmin)
