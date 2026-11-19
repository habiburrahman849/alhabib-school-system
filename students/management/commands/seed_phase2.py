from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from academics.models import SchoolClass, Section

from students.locking import lock_student_records
from students.models import Guardian, GuardianInteraction, Student, StudentEnrollment
from students.services import audit_change, current_year, next_roll


class Command(BaseCommand):
    help = 'Add 12 fictional guardians, 20 enrolled sample students, and six guardian interactions.'

    @transaction.atomic
    def handle(self, *args, **options):
        lock_student_records()
        year = current_year()
        classes = list(SchoolClass.objects.filter(is_active=True).order_by('display_order', 'class_name')[:4])
        if not year or not classes:
            raise CommandError('Phase 2 needs a current academic year and an active class. Run seed_phase1 or set them in Academics.')

        today = timezone.localdate()
        admission_date = min(max(today, year.start_date), year.end_date)
        counters = dict(guardians=0, students=0, enrollments=0, interactions=0)
        guardians = []
        for index in range(1, 13):
            cnic = f'DEMO{index:09d}'
            guardian = Guardian.objects.filter(cnic=cnic).first()
            if guardian is None:
                guardian = Guardian.objects.create(
                    full_name=f'Sample Guardian {index:02d}', cnic=cnic, relation='Other', relation_other='Guardian',
                    student_relation='Other', student_relation_other='Ward',
                    occupation='Other', occupation_other='Sample occupation',
                    phone=f'0000000{index:04d}', address='Fictional sample address',
                )
                counters['guardians'] += 1
                audit_change(None, 'Create', guardian)
            guardians.append(guardian)

        students = []
        for index in range(1, 21):
            registration = f'AHS-DEMO-{index:04d}'
            student = Student.objects.filter(registration_no=registration).first()
            if student is None:
                school_class = classes[(index - 1) % len(classes)]
                student = Student.objects.create(
                    registration_no=registration, first_name='Sample', last_name=f'Student {index:02d}',
                    gender=Student.Gender.FEMALE if index % 2 else Student.Gender.MALE,
                    date_of_birth=date(admission_date.year - 5 - (index % len(classes)), 1, (index % 26) + 1),
                    admission_date=admission_date, admission_class=school_class,
                    father_name=f'Sample Parent {(index - 1) % len(guardians) + 1:02d}',
                    home_address='Fictional student address', guardian=guardians[(index - 1) % len(guardians)],
                )
                counters['students'] += 1
                audit_change(None, 'Create', student)
            students.append(student)
            if not student.enrollments.exists():
                school_class = student.admission_class if student.admission_class.is_active else classes[0]
                section = school_class.sections.filter(is_active=True).order_by('section_name', 'pk').first()
                if section is None:
                    section = self.create_sample_section(school_class)
                placement = StudentEnrollment.objects.create(
                    student=student, academic_year=year, school_class=school_class, section=section,
                    roll_no=next_roll(year, school_class, section),
                )
                counters['enrollments'] += 1
                audit_change(None, 'Create', placement)

        for index, student in enumerate(students[:6]):
            interaction_type = GuardianInteraction.Type.values[index % len(GuardianInteraction.Type)]
            if not student.interactions.filter(guardian=student.guardian, interaction_type=interaction_type).exists():
                entry = GuardianInteraction.objects.create(
                    guardian=student.guardian, student=student, interaction_type=interaction_type,
                    interaction_date=admission_date, details='Fictional guardian interaction for demonstration.',
                    status=GuardianInteraction.Status.OPEN if index % 2 else GuardianInteraction.Status.RESOLVED,
                )
                counters['interactions'] += 1
                audit_change(None, 'Create', entry)
        summary = ', '.join(f'{total} {label}' for label, total in counters.items())
        self.stdout.write(self.style.SUCCESS(f'Created {summary}.'))

    def create_sample_section(self, school_class):
        existing_names = set(school_class.sections.values_list('section_name', flat=True))
        name, suffix = 'A', 0
        while name in existing_names:
            suffix += 1
            name = f'Sample {suffix}'
        section, created = Section.objects.get_or_create(school_class=school_class, section_name=name)
        if created:
            audit_change(None, 'Create', section)
        return section
