from datetime import date
from decimal import Decimal
from io import BytesIO, StringIO
from tempfile import TemporaryDirectory

from PIL import Image
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db.models.deletion import ProtectedError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from academics.models import AcademicYear, SchoolClass, Section, Subject
from accounts.models import AuditLog, UserProfile
from attendance.models import StaffAttendance

from .models import Staff, StaffWizard, TeacherAssignment
from .services import teacher_can_mark


class StaffWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('principal', password='Principal$4582')
        cls.year = AcademicYear.objects.create(year_name='2026–27', start_date=date(2026, 7, 1),
                                               end_date=date(2027, 6, 30), is_current=True)
        cls.school_class = SchoolClass.objects.create(class_name='Grade One')
        cls.section = Section.objects.create(school_class=cls.school_class, section_name='A')
        cls.subject = Subject.objects.create(subject_name='Maths', subject_code='MTH')

    def setUp(self):
        self.client.force_login(self.admin)
        media = self.enterContext(TemporaryDirectory())
        self.enterContext(self.settings(MEDIA_ROOT=media))

    def start(self, **updates):
        values = {
            'full_name': 'Amina Teacher', 'staff_type': 'Teacher', 'cnic': '12345-1234567-1',
            'phone': '03001234567', 'join_date': '2026-11-01', 'father_name': 'Ali Ahmed',
            'gender': 'Female', 'date_of_birth': '1990-01-10', 'address': 'Main Road',
            'action': 'next', 'step': 1,
        }
        return self.client.post(reverse('staff:add'), {**values, **updates})

    def step(self, staff, step, action='next', **data):
        state = StaffWizard.objects.get(staff=staff)
        return self.client.post(reverse('staff:edit_draft', args=[staff.pk]), {
            'step': step, 'action': action, 'revision': state.revision, **data,
        })

    def advance(self, staff, **salary):
        self.assertEqual(self.step(staff, 2, qualification='Masters', specialization='Maths').status_code, 302)
        self.assertEqual(self.step(staff, 3, has_experience='no').status_code, 302)
        values = {'basic_salary': '30000.50', 'allowances': '1250.25', **salary}
        return self.step(staff, 4, **values)

    @staticmethod
    def pdf(name):
        return SimpleUploadedFile(name, b'%PDF-1.4\n%%EOF', content_type='application/pdf')

    @staticmethod
    def photo():
        pixels = BytesIO()
        Image.new('RGB', (35, 45)).save(pixels, format='PNG')
        return SimpleUploadedFile('Staff Picture.png', pixels.getvalue(), content_type='image/png')

    def finalize(self, staff, **changes):
        documents = {
            'photo': self.photo(),
            'cnic_front': self.pdf('card front.pdf'), 'cnic_back': self.pdf('card back.pdf'),
            'cv_file': self.pdf('Teacher CV.pdf'),
        }
        return self.step(staff, 5, 'finalize', **{**documents, **changes})

    def add_staff(self):
        response = self.start()
        self.assertEqual(response.status_code, 302)
        staff = Staff.objects.get(full_name='Amina Teacher')
        self.assertEqual(self.advance(staff).status_code, 302)
        self.assertRedirects(self.finalize(staff), reverse('staff:success', args=[staff.pk]))
        staff.refresh_from_db()
        return staff

    def test_staff_validation_account_assignment_head_and_deactivation(self):
        bad = self.start(full_name='Bad1', father_name='Parent1', cnic='1234', phone='04123456789')
        for name in ('full_name', 'father_name', 'cnic', 'phone'):
            self.assertIn(name, bad.context['form'].errors)
        self.assertContains(bad, 'required-marker')
        staff = self.add_staff()
        self.assertEqual(staff.basic_salary, Decimal('30000.50'))
        account = User.objects.create_user('existingteacher', password='Teacher$4582')
        self.assertEqual(self.client.post(reverse('staff:account', args=[staff.pk]), {'account': account.pk}).status_code, 302)
        self.assertEqual(UserProfile.objects.get(user=account).staff, staff)
        assignment = {'staff': staff.pk, 'school_class': self.school_class.pk, 'section': self.section.pk,
                      'academic_year': self.year.pk, 'subject': self.subject.pk}
        self.assertRedirects(self.client.post(reverse('staff:add_assignment'), assignment), reverse('staff:assignments'))
        self.assertTrue(teacher_can_mark(staff, self.school_class, self.section, self.subject, self.year))
        self.assertContains(self.client.post(reverse('staff:add_assignment'), assignment), 'already exists')
        self.assertRedirects(self.client.post(reverse('staff:section_head', args=[self.section.pk]), {
            'teacher': staff.pk,
        }), reverse('staff:assignments'))
        self.section.refresh_from_db()
        self.assertEqual(self.section.head_teacher, staff)
        self.assertContains(self.client.get(reverse('students:roster')), 'Head · Amina Teacher')
        self.assertRedirects(self.client.post(reverse('staff:deactivate', args=[staff.pk]), {
            'leave_date': '2026-11-18',
        }), reverse('staff:profile', args=[staff.pk]))
        staff.refresh_from_db()
        self.assertFalse(staff.is_active)
        self.assertEqual(staff.status, Staff.Status.INACTIVE)
        self.assertEqual(staff.leave_date, date(2026, 11, 18))
        self.assertTrue(AuditLog.objects.filter(user=self.admin, table_name='staff_staff', action='Update').exists())
        with self.assertRaises(ProtectedError):
            staff.delete()

    def test_create_teacher_account_requires_first_login_password_change(self):
        staff = self.add_staff()
        response = self.client.post(reverse('staff:account', args=[staff.pk]), {
            'mode': 'create', 'username': 'newteacher', 'password1': 'Teacher$4582', 'password2': 'Teacher$4582',
        })
        self.assertRedirects(response, reverse('staff:profile', args=[staff.pk]))
        profile = UserProfile.objects.get(user__username='newteacher')
        self.assertEqual(profile.staff, staff)
        self.assertEqual(profile.role, 'Teacher')
        self.assertTrue(profile.must_change_password)

    def test_drafts_resume_conditional_experience_and_saved_uploads(self):
        self.assertRedirects(self.start(action='save', full_name=''), reverse('staff:directory') + '?state=Draft')
        staff = Staff.objects.get()
        self.assertEqual(staff.status, Staff.Status.DRAFT)
        self.assertFalse(staff.is_active)
        self.assertRegex(staff.staff_code, rf'^STF-001-{timezone.localdate().year}$')
        self.assertNotContains(self.client.get(reverse('staff:directory')), staff.staff_code)
        draft = reverse('staff:edit_draft', args=[staff.pk])
        self.assertContains(self.client.get(reverse('staff:directory') + '?state=Draft'), draft)
        self.assertNotContains(self.client.get(draft), 'aria-label="Staff and attendance"')
        self.assertEqual(self.client.get(reverse('staff:profile', args=[staff.pk])).status_code, 404)
        self.assertEqual(self.step(staff, 1, full_name='Amina Teacher', staff_type='Teacher', cnic='12345-1234567-1',
                                   phone='03001234567', join_date='2026-11-01', father_name='Ali Ahmed',
                                   gender='Female', date_of_birth='1990-01-10', address='Main Road').status_code, 302)
        self.assertEqual(self.step(staff, 2, qualification='Masters', specialization='Maths').status_code, 302)
        missing_choice = self.step(staff, 3)
        self.assertIn('has_experience', missing_choice.context['form'].errors)
        incomplete = self.step(staff, 3, has_experience='yes')
        self.assertEqual(set(incomplete.context['form'].errors), {'previous_institution', 'experience_years'})
        self.assertEqual(self.step(staff, 3, has_experience='yes', previous_institution='Old School',
                                   experience_years='2.5').status_code, 302)
        self.assertEqual(self.step(staff, 4, basic_salary='30000.50', allowances='1250.25').status_code, 302)
        response = self.step(staff, 5, 'save', cnic_front=self.pdf('My exact file name.pdf'))
        self.assertEqual(response.status_code, 302)
        self.assertContains(self.client.get(draft), 'My exact file name.pdf')
        invalid = self.step(staff, 5, 'finalize', certificates_file=SimpleUploadedFile('data.pdf', b'not pdf'))
        self.assertEqual(set(invalid.context['form'].errors), {'photo', 'cnic_back', 'cv_file', 'certificates_file'})
        oversize = self.step(staff, 5, 'save', cv_file=SimpleUploadedFile('large.pdf', b'x' * (5 * 1024 * 1024 + 1)))
        self.assertContains(oversize, 'exceeds the 5 MB limit')
        response = self.step(staff, 5, 'finalize', cnic_back=self.pdf('back.pdf'), cv_file=self.pdf('cv.pdf'),
                             photo=self.photo(), remarks='Joining confirmed')
        self.assertRedirects(response, reverse('staff:success', args=[staff.pk]))
        staff.refresh_from_db()
        self.assertEqual(staff.status, Staff.Status.ACTIVE)
        self.assertEqual(staff.experience_years, Decimal('2.5'))
        self.assertEqual(staff.total_salary, Decimal('31250.75'))
        self.assertEqual(staff.upload_names['cnic_front'], 'My exact file name.pdf')
        self.assertFalse(StaffWizard.objects.filter(staff=staff).exists())
        printed = self.client.get(reverse('staff:print', args=[staff.pk]) + '?print=1')
        self.assertContains(printed, 'Principal Signature')
        self.assertContains(printed, 'Attached Documents Checklist')
        self.assertContains(printed, reverse('staff:document', args=[staff.pk, 'photo']))
        self.assertNotContains(printed, reverse('staff:document', args=[staff.pk, 'cnic_front']))
        self.assertTrue(AuditLog.objects.filter(action='Print', record_id=str(staff.pk)).exists())
        cv = reverse('staff:document', args=[staff.pk, 'cv_file'])
        profile = self.client.get(reverse('staff:profile', args=[staff.pk]))
        self.assertContains(profile, cv + '?preview=1')
        self.assertContains(profile, cv + '?download=1')
        self.assertContains(profile, 'View passport photo')
        for query, disposition in [('preview=1', 'inline'), ('download=1', 'attachment')]:
            document = self.client.get(f'{cv}?{query}')
            self.assertEqual(document.status_code, 200)
            self.assertEqual(document['Content-Type'], 'application/pdf')
            self.assertTrue(document['Content-Disposition'].startswith(disposition))
            self.assertTrue(b''.join(document.streaming_content).startswith(b'%PDF-'))
        self.client.force_login(User.objects.create_user('otherteacher'))
        self.assertEqual(self.client.get(reverse('staff:document', args=[staff.pk, 'cnic_front'])).status_code, 403)
        self.assertEqual(self.client.get(cv + '?preview=1').status_code, 403)

    def test_duplicate_cnic_and_username_and_restricted_staff_login(self):
        existing = self.add_staff()
        duplicate = self.start(full_name='Other Person')
        self.assertContains(duplicate, reverse('staff:profile', args=[existing.pk]))
        self.assertIn('cnic', duplicate.context['form'].errors)
        self.assertEqual(Staff.objects.count(), 1)
        User.objects.create_user('taken-name')
        self.assertEqual(self.start(full_name='Sana Clerk', cnic='12345-1234567-2', staff_type='Clerk').status_code, 302)
        clerk = Staff.objects.get(full_name='Sana Clerk')
        self.assertNotEqual(clerk.staff_code, existing.staff_code)
        duplicate = self.advance(clerk, create_login='yes', username='Taken-Name')
        self.assertIn('username', duplicate.context['form'].errors)
        self.assertEqual(self.step(clerk, 4, basic_salary='10.10', create_login='yes', username='sana-clerk').status_code, 302)
        self.assertFalse(User.objects.filter(username='sana-clerk').exists())
        missing = self.finalize(clerk, photo='', cv_file='')
        self.assertEqual(set(missing.context['form'].errors), {'photo', 'cv_file'})
        self.assertContains(missing, 'badge badge-danger', count=4)
        clerk.refresh_from_db()
        self.assertEqual(clerk.status, Staff.Status.DRAFT)
        self.assertFalse(User.objects.filter(username='sana-clerk').exists())
        response = self.finalize(clerk)
        self.assertContains(response, 'Congratulations!')
        self.assertContains(response, 'Temporary password')
        self.assertIn('no-store', response['Cache-Control'])
        profile = UserProfile.objects.get(user__username='sana-clerk')
        self.assertEqual(profile.role, 'Staff')
        self.assertTrue(profile.must_change_password)
        self.assertNotContains(self.client.get(reverse('staff:success', args=[clerk.pk])), 'Temporary password')
        self.client.force_login(profile.user)
        self.assertRedirects(self.client.get(reverse('staff:portal')), reverse('accounts:password_change'))
        profile.must_change_password = False
        profile.save()
        self.assertContains(self.client.get(reverse('staff:portal')), 'Sana Clerk')
        self.assertEqual(self.client.get(reverse('students:directory')).status_code, 403)
        self.assertEqual(self.client.get(reverse('attendance:mine')).status_code, 403)

    def test_active_edit_draft_preserves_live_values_until_finalized(self):
        staff = self.add_staff()
        edit = reverse('staff:edit', args=[staff.pk])
        fields = {name: getattr(staff, name) for name in
                  ('staff_type', 'father_name', 'gender', 'date_of_birth', 'cnic', 'phone', 'join_date', 'address')}
        response = self.client.post(edit, {**fields, 'full_name': 'Amina Updated', 'step': 1, 'action': 'next'})
        self.assertEqual(response.status_code, 302)
        staff.refresh_from_db()
        self.assertEqual(staff.full_name, 'Amina Teacher')
        self.assertTrue(staff.is_active)
        self.assertContains(self.client.get(reverse('staff:directory') + '?state=Draft'), 'Draft changes')
        self.assertEqual(self.advance(staff).status_code, 302)
        self.assertRedirects(self.step(staff, 5, 'finalize'), reverse('staff:success', args=[staff.pk]))
        staff.refresh_from_db()
        self.assertEqual(staff.full_name, 'Amina Updated')
        self.assertTrue(staff.cnic_front)

    def test_seed_is_repeatable(self):
        call_command('seed_phase3', stdout=StringIO())
        call_command('seed_phase3', stdout=StringIO())
        self.assertEqual(Staff.objects.count(), 3)
        self.assertEqual(TeacherAssignment.objects.count(), 2)
        self.assertEqual(StaffAttendance.objects.count(), 2)
