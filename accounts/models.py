from django.db import models
from django.contrib.auth.models import User


class UserProfile(models.Model):
    ROLE_CHOICES = [
        ('Admin', 'Admin (Principal / Accountant / Clerk)'),
        ('Teacher', 'Teacher'),
        ('Staff', 'Staff'),
    ]

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='Teacher')
    failed_login_count = models.PositiveIntegerField(default=0)
    must_change_password = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    staff = models.OneToOneField('staff.Staff', null=True, blank=True, on_delete=models.SET_NULL, related_name='user_profile')

    def __str__(self):
        return f"{self.user.username} ({self.role})"


class SystemSettings(models.Model):
    setting_key = models.CharField(max_length=100, primary_key=True)
    setting_value = models.TextField()
    description = models.CharField(max_length=255, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "System Settings"

    def __str__(self):
        return f"{self.setting_key} = {self.setting_value}"


class AuditLog(models.Model):
    ACTION_CHOICES = [
        ('Create', 'Create'),
        ('Update', 'Update'),
        ('Delete', 'Delete'),
        ('Login', 'Login'),
        ('Print', 'Print'),
        ('Override', 'Override'),
    ]

    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    table_name = models.CharField(max_length=100)
    record_id = models.CharField(max_length=50, blank=True)
    old_value = models.TextField(blank=True)
    new_value = models.TextField(blank=True)
    action_time = models.DateTimeField(auto_now_add=True)
    computer_name = models.CharField(max_length=100, blank=True)

    def __str__(self):
        return f"{self.action} on {self.table_name} by {self.user}"


class Notification(models.Model):
    to_user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notifications')
    title = models.CharField(max_length=150)
    message = models.TextField()
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.title} -> {self.to_user.username}"


class SavedReportTemplate(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='report_templates')
    report_name = models.CharField(max_length=150)
    filter_json = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.report_name} ({self.user.username})"
