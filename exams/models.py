from django.conf import settings
from django.db import models
from django.db.models import F, Q


class Exam(models.Model):
    class Type(models.TextChoices):
        WEEKLY = 'Weekly'
        FIRST_TERM = 'FirstTerm', 'First Term'
        SECOND_TERM = 'SecondTerm', 'Second Term'
        FINAL_TERM = 'FinalTerm', 'Final Term'

    name = models.CharField(max_length=120)
    exam_type = models.CharField(max_length=10, choices=Type)
    academic_year = models.ForeignKey('academics.AcademicYear', on_delete=models.PROTECT)
    start_date = models.DateField()
    end_date = models.DateField()
    is_active = models.BooleanField(default=True)
    is_locked = models.BooleanField(default=False)

    class Meta:
        ordering = ('-start_date', '-pk')
        constraints = [
            models.CheckConstraint(condition=Q(end_date__gte=F('start_date')), name='exams_dates_in_order'),
            models.UniqueConstraint(fields=('academic_year', 'exam_type', 'name', 'start_date'),
                                    name='exams_unique_session'),
        ]

    def __str__(self):
        return self.name


class ExamSubject(models.Model):
    exam = models.ForeignKey(Exam, on_delete=models.PROTECT, related_name='scheduled_subjects')
    school_class = models.ForeignKey('academics.SchoolClass', on_delete=models.PROTECT)
    subject = models.ForeignKey('academics.Subject', on_delete=models.PROTECT)
    total_marks = models.PositiveIntegerField()
    pass_marks = models.PositiveIntegerField()
    exam_date = models.DateField()

    class Meta:
        ordering = ('exam_date', 'pk')
        unique_together = ('exam', 'school_class', 'subject')
        constraints = [
            models.CheckConstraint(condition=Q(total_marks__lte=9999, pass_marks__lte=F('total_marks')),
                                   name='exams_subject_marks_valid'),
        ]


class Mark(models.Model):
    exam = models.ForeignKey(Exam, on_delete=models.PROTECT, related_name='marks')
    enrollment = models.ForeignKey('students.StudentEnrollment', on_delete=models.PROTECT)
    subject = models.ForeignKey('academics.Subject', on_delete=models.PROTECT)
    obtained_marks = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    is_absent = models.BooleanField(default=False)
    entered_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    entered_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('exam', 'enrollment', 'subject')
        constraints = [
            models.CheckConstraint(
                condition=Q(is_absent=True, obtained_marks__isnull=True)
                | Q(is_absent=False, obtained_marks__isnull=False, obtained_marks__gte=0),
                name='exams_mark_score_or_absence',
            ),
        ]


class GradingScale(models.Model):
    min_percent = models.DecimalField(max_digits=5, decimal_places=2)
    max_percent = models.DecimalField(max_digits=5, decimal_places=2)
    grade = models.CharField(max_length=12)
    remarks = models.CharField(max_length=160, blank=True)

    class Meta:
        ordering = ('-min_percent', 'pk')
        constraints = [
            models.CheckConstraint(condition=Q(min_percent__gte=0, max_percent__lte=100, max_percent__gte=F('min_percent')),
                                   name='exams_grade_range_valid'),
        ]

    def __str__(self):
        return f'{self.grade} ({self.min_percent}%–{self.max_percent}%)'


class ExamResult(models.Model):
    class Status(models.TextChoices):
        PASS = 'Pass'
        FAIL = 'Fail'

    exam = models.ForeignKey(Exam, on_delete=models.PROTECT, related_name='results')
    enrollment = models.ForeignKey('students.StudentEnrollment', on_delete=models.PROTECT, related_name='exam_results')
    total_obtained = models.DecimalField(max_digits=12, decimal_places=2)
    total_max = models.DecimalField(max_digits=12, decimal_places=2)
    percentage = models.DecimalField(max_digits=5, decimal_places=2)
    grade = models.CharField(max_length=12)
    class_rank = models.PositiveIntegerField()
    section_rank = models.PositiveIntegerField()
    result_status = models.CharField(max_length=4, choices=Status)

    class Meta:
        unique_together = ('exam', 'enrollment')


class WeeklyTest(models.Model):
    class Status(models.TextChoices):
        DUE = 'Due'
        DONE = 'Done'
        MISSED = 'Missed'

    academic_year = models.ForeignKey('academics.AcademicYear', on_delete=models.PROTECT)
    school_class = models.ForeignKey('academics.SchoolClass', on_delete=models.PROTECT)
    section = models.ForeignKey('academics.Section', on_delete=models.PROTECT)
    subject = models.ForeignKey('academics.Subject', on_delete=models.PROTECT)
    staff = models.ForeignKey('staff.Staff', on_delete=models.PROTECT)
    week_start = models.DateField(db_index=True)
    due_date = models.DateField()
    exam = models.ForeignKey(Exam, on_delete=models.PROTECT, null=True, blank=True, related_name='weekly_tests')
    status = models.CharField(max_length=6, choices=Status, default=Status.DUE)

    class Meta:
        ordering = ('-week_start', 'due_date', 'pk')
        unique_together = ('staff', 'school_class', 'section', 'subject', 'week_start')
        constraints = [
            models.CheckConstraint(condition=Q(due_date__gte=F('week_start')), name='exams_weekly_test_dates_in_order'),
        ]


class TeacherRanking(models.Model):
    staff = models.ForeignKey('staff.Staff', on_delete=models.PROTECT)
    month = models.DateField(db_index=True)
    hours_worked = models.DecimalField(max_digits=9, decimal_places=2)
    present_days = models.PositiveIntegerField()
    tests_due = models.PositiveIntegerField()
    tests_done = models.PositiveIntegerField()
    score = models.DecimalField(max_digits=5, decimal_places=2)
    rank = models.PositiveIntegerField()

    class Meta:
        ordering = ('rank', 'staff__full_name', 'pk')
        unique_together = ('staff', 'month')
        constraints = [
            models.CheckConstraint(condition=Q(month__day=1), name='exams_teacher_ranking_month_first'),
        ]
