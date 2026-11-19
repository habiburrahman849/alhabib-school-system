from django.conf import settings
from django.db import models


class StaffAttendance(models.Model):
    class Status(models.TextChoices):
        PRESENT = 'Present'
        ABSENT = 'Absent'
        LATE = 'Late'
        LEAVE = 'Leave'

    class Source(models.TextChoices):
        BUTTON = 'Button'
        MANUAL = 'Manual'

    staff = models.ForeignKey('staff.Staff', on_delete=models.PROTECT, related_name='attendance_records')
    attendance_date = models.DateField()
    check_in_time = models.DateTimeField(null=True, blank=True)
    check_out_time = models.DateTimeField(null=True, blank=True)
    hours_worked = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status)
    source = models.CharField(max_length=10, choices=Source)
    manual_edited_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    remarks = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('staff', 'attendance_date')
        ordering = ['-attendance_date', '-pk']

    def __str__(self):
        return f'{self.staff} · {self.attendance_date}'


class Holiday(models.Model):
    holiday_date = models.DateField(unique=True)
    title = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['holiday_date']

    def __str__(self):
        return self.title


class AttendanceJobRun(models.Model):
    job = models.CharField(max_length=40)
    run_date = models.DateField()

    class Meta:
        unique_together = ('job', 'run_date')
