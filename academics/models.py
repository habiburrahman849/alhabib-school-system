from django.db import connections, models, router, transaction
from django.utils import timezone


class AcademicYear(models.Model):
    year_name = models.CharField(max_length=50, unique=True)  # e.g., "2026-2027"
    start_date = models.DateField()
    end_date = models.DateField()
    is_current = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['is_current'], condition=models.Q(is_current=True),
                name='academics_single_current_year',
            ),
        ]

    @classmethod
    def lock_calendar(cls, using='default'):
        connection = connections[using]
        if connection.vendor == 'postgresql':
            # Unlike row locks, this also serializes changes when no year exists.
            table = connection.ops.quote_name(cls._meta.db_table)
            with connection.cursor() as cursor:
                cursor.execute(f'LOCK TABLE {table} IN SHARE ROW EXCLUSIVE MODE')

    def validate_constraints(self, exclude=None):
        # Saving a current year replaces the previous one. The database still
        # enforces uniqueness, including for writes that bypass save().
        super().validate_constraints(exclude={*(exclude or ()), 'is_current'})

    def save(self, *, force_insert=False, force_update=False, using=None, update_fields=None):
        using = using or router.db_for_write(type(self), instance=self)
        with transaction.atomic(using=using):
            if self.is_current and (update_fields is None or 'is_current' in update_fields):
                self.lock_calendar(using)
                type(self).objects.using(using).filter(is_current=True).exclude(pk=self.pk).update(
                    is_current=False, updated_at=timezone.now(),
                )
            super().save(force_insert=force_insert, force_update=force_update,
                         using=using, update_fields=update_fields)

    def __str__(self):
        return f"{self.year_name} (Current)" if self.is_current else self.year_name


class SchoolClass(models.Model):
    class_name = models.CharField(max_length=50, unique=True)  # e.g., PG, Nursery, Prep, 1st..10th
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Class"
        verbose_name_plural = "Classes"
        ordering = ['display_order']

    def __str__(self):
        return self.class_name


class Section(models.Model):
    GENDER_CHOICES = [
        ('Combined', 'Combined'),
        ('Boys', 'Boys'),
        ('Girls', 'Girls'),
    ]

    school_class = models.ForeignKey(SchoolClass, on_delete=models.CASCADE, related_name='sections')
    section_name = models.CharField(max_length=20)  # e.g., A, B
    gender_type = models.CharField(max_length=20, choices=GENDER_CHOICES, default='Combined')
    capacity = models.PositiveIntegerField(default=40)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    head_teacher = models.ForeignKey('staff.Staff', null=True, blank=True, on_delete=models.SET_NULL,
                                     related_name='headed_sections')

    class Meta:
        unique_together = ('school_class', 'section_name')

    def __str__(self):
        return f"{self.school_class.class_name} - {self.section_name} ({self.gender_type})"


class Subject(models.Model):
    subject_name = models.CharField(max_length=100, unique=True)
    subject_code = models.CharField(max_length=20, unique=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.subject_name} ({self.subject_code})"


class ClassSubject(models.Model):
    school_class = models.ForeignKey(SchoolClass, on_delete=models.CASCADE, related_name='class_subjects')
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE)
    academic_year = models.ForeignKey(AcademicYear, on_delete=models.CASCADE)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('school_class', 'subject', 'academic_year')

    def __str__(self):
        return f"{self.school_class.class_name} - {self.subject.subject_name} ({self.academic_year.year_name})"


class Period(models.Model):
    period_no = models.PositiveIntegerField(primary_key=True)
    start_time = models.TimeField()
    end_time = models.TimeField()
    is_break = models.BooleanField(default=False)

    class Meta:
        ordering = ['period_no']
        constraints = [
            models.CheckConstraint(condition=models.Q(start_time__lt=models.F('end_time')),
                                   name='academics_period_valid_time'),
        ]

    def __str__(self):
        return str(self.period_no)


class Timetable(models.Model):
    academic_year = models.ForeignKey(AcademicYear, on_delete=models.PROTECT)
    school_class = models.ForeignKey(SchoolClass, on_delete=models.PROTECT)
    section = models.ForeignKey(Section, on_delete=models.PROTECT)
    subject = models.ForeignKey(Subject, on_delete=models.PROTECT)
    staff = models.ForeignKey('staff.Staff', on_delete=models.PROTECT)
    period = models.ForeignKey(Period, on_delete=models.PROTECT)
    day_of_week = models.PositiveSmallIntegerField()

    class Meta:
        unique_together = (
            ('academic_year', 'staff', 'day_of_week', 'period'),
            ('academic_year', 'school_class', 'section', 'day_of_week', 'period'),
        )
        constraints = [
            models.CheckConstraint(condition=models.Q(day_of_week__lte=5), name='academics_timetable_valid_day'),
        ]
