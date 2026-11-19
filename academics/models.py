from django.db import models


class AcademicYear(models.Model):
    year_name = models.CharField(max_length=50, unique=True)  # e.g., "2026-2027"
    start_date = models.DateField()
    end_date = models.DateField()
    is_current = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        # Ensure only one academic year is marked as current at a time
        if self.is_current:
            AcademicYear.objects.exclude(pk=self.pk).update(is_current=False)
        super().save(*args, **kwargs)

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
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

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
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('school_class', 'subject', 'academic_year')

    def __str__(self):
        return f"{self.school_class.class_name} - {self.subject.subject_name} ({self.academic_year.year_name})"
