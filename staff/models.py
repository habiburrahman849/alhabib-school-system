from decimal import Decimal

from django.db import models, router, transaction
from django.db.models.deletion import ProtectedError
from django.utils import timezone

from .locking import lock_staff_wizard


class StaffQuerySet(models.QuerySet):
    def delete(self):
        raise ProtectedError('Deactivate staff records instead of deleting them.', self)


class Staff(models.Model):
    class Type(models.TextChoices):
        TEACHER = 'Teacher'
        CLERK = 'Clerk'
        PEON = 'Peon'
        GUARD = 'Guard'
        OTHER = 'Other'

    class Status(models.TextChoices):
        DRAFT = 'Draft'
        ACTIVE = 'Active'
        INACTIVE = 'Inactive'

    class Gender(models.TextChoices):
        MALE = 'Male'
        FEMALE = 'Female'

    staff_code = models.CharField(max_length=24, unique=True, blank=True, editable=False)
    status = models.CharField(max_length=8, choices=Status, default=Status.ACTIVE)
    full_name = models.CharField(max_length=150, blank=True)
    father_name = models.CharField(max_length=120, blank=True)
    gender = models.CharField(max_length=6, choices=Gender, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    address = models.TextField(blank=True)
    staff_type = models.CharField(max_length=10, choices=Type, blank=True)
    cnic = models.CharField('CNIC', max_length=15, db_index=True, blank=True)
    qualification = models.CharField(max_length=150, blank=True)
    specialization = models.CharField(max_length=120, blank=True)
    degree_title = models.CharField(max_length=120, blank=True)
    university_board = models.CharField(max_length=150, blank=True)
    passing_year = models.PositiveIntegerField(null=True, blank=True)
    professional_qualification = models.CharField(max_length=100, blank=True)
    has_experience = models.BooleanField(default=False)
    previous_institution = models.CharField(max_length=150, blank=True)
    experience_years = models.DecimalField(max_digits=4, decimal_places=1, default=Decimal('0.0'))
    previous_designation = models.CharField(max_length=100, blank=True)
    experience_remarks = models.TextField(blank=True)
    phone = models.CharField(max_length=11, blank=True)
    email = models.EmailField(blank=True)
    join_date = models.DateField(null=True, blank=True)
    leave_date = models.DateField(null=True, blank=True)
    basic_salary = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    allowances = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'))
    bank_name = models.CharField(max_length=100, blank=True)
    bank_account_no = models.CharField(max_length=60, blank=True)
    photo = models.ImageField(upload_to='staff/photos/', blank=True, null=True)
    cnic_front = models.FileField(upload_to='staff/docs/', blank=True, null=True)
    cnic_back = models.FileField(upload_to='staff/docs/', blank=True, null=True)
    cv_file = models.FileField(upload_to='staff/docs/', blank=True, null=True)
    certificates_file = models.FileField(upload_to='staff/docs/', blank=True, null=True)
    remarks = models.TextField(blank=True)
    upload_names = models.JSONField(default=dict, blank=True, editable=False)
    is_active = models.BooleanField(default=True)
    rating = models.DecimalField(max_digits=4, decimal_places=2, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = StaffQuerySet.as_manager()

    class Meta:
        ordering = ['full_name', 'pk']
        constraints = [
            models.UniqueConstraint(fields=['cnic'], condition=~models.Q(cnic=''), name='staff_unique_nonempty_cnic'),
        ]

    @property
    def total_salary(self):
        return self.basic_salary + self.allowances

    def save(self, *args, **kwargs):
        if self.staff_code:
            return super().save(*args, **kwargs)
        from .selectors import next_staff_code

        using = kwargs.get('using') or router.db_for_write(Staff, instance=self)
        with transaction.atomic(using=using):
            lock_staff_wizard(using)
            self.staff_code = next_staff_code((self.join_date or timezone.localdate()).year, using)
            return super().save(*args, **kwargs)

    def delete(self, using=None, keep_parents=False):
        raise ProtectedError('Deactivate staff records instead of deleting them.', [self])

    def __str__(self):
        return self.full_name or self.staff_code


class StaffWizard(models.Model):
    staff = models.OneToOneField(Staff, on_delete=models.PROTECT, related_name='wizard')
    data = models.JSONField(default=dict)
    completed_step = models.PositiveSmallIntegerField(default=0)
    revision = models.PositiveIntegerField(default=0)


class TeacherAssignment(models.Model):
    staff = models.ForeignKey(Staff, on_delete=models.PROTECT, related_name='assignments')
    school_class = models.ForeignKey('academics.SchoolClass', on_delete=models.PROTECT)
    section = models.ForeignKey('academics.Section', on_delete=models.PROTECT)
    subject = models.ForeignKey('academics.Subject', on_delete=models.PROTECT)
    academic_year = models.ForeignKey('academics.AcademicYear', on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('staff', 'school_class', 'section', 'subject', 'academic_year')

    def __str__(self):
        return f'{self.staff} · {self.school_class} / {self.section.section_name} · {self.subject}'
