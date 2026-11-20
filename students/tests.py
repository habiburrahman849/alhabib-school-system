from datetime import date
from decimal import Decimal
from io import BytesIO, StringIO
from tempfile import TemporaryDirectory

from PIL import Image
from docx import Document
from docx.shared import Mm

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from academics.models import AcademicYear, SchoolClass, Section
from accounts.models import AuditLog, SystemSettings

from .models import AdmissionDraft, Guardian, GuardianInteraction, Student, StudentEnrollment, StudentExit, StudentSibling


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class StudentWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('principal', password='School$Portal123')
        cls.teacher = User.objects.create_user('teacher', password='School$Teacher123')
        cls.year = AcademicYear.objects.create(
            year_name='2026-2027', start_date=date(2026, 7, 1), end_date=date(2027, 6, 30), is_current=True,
        )
        cls.school_class = SchoolClass.objects.create(class_name='1st')
        cls.other_class = SchoolClass.objects.create(class_name='2nd', display_order=2)
        cls.section = Section.objects.create(school_class=cls.school_class, section_name='A')
        cls.other_section = Section.objects.create(school_class=cls.other_class, section_name='A')
        cls.guardian = Guardian.objects.create(
            full_name='Sample Parent', cnic='12345-1111111-1', phone='03001234567', relation='Father', student_relation='Son', address='Test address',
        )

    def setUp(self):
        self.client.force_login(self.admin)
        self.enterContext(self.settings(MEDIA_ROOT=self.enterContext(TemporaryDirectory())))

    def admission(self, **changed):
        return {
            'student-first_name': 'Ali', 'student-last_name': 'Sample', 'student-gender': 'Male',
            'student-date_of_birth': '2018-01-20', 'student-admission_date': '2026-11-19',
            'student-admission_class': self.school_class.pk, 'student-father_name': 'Example Father',
            'student-home_address': 'Example address', 'student-status': 'Active',
            'guardian_mode': 'existing', 'guardian': self.guardian.pk,
            'enrollment-academic_year': self.year.pk, 'enrollment-school_class': self.school_class.pk,
            'enrollment-section': self.section.pk, 'enrollment-roll_no': '', 'enrollment-result': 'Pending',
            **changed,
        }

    def basic(self, **changed):
        info = self.admission(**changed)
        return {
            **{name: info.get(f'student-{name}', '') for name in (
                'first_name', 'last_name', 'gender', 'date_of_birth', 'admission_date', 'admission_class', 'gr_no',
            )},
            'section': info['enrollment-section'], 'roll_no': info['enrollment-roll_no'],
            'registration_no': info.get('student-registration_no', ''),
            'override_registration': bool(info.get('student-registration_no')),
        }

    def contact(self, **changed):
        info = self.admission(**changed)
        return {
            **{name: info.get(f'student-{name}', '') for name in
               ('father_name', 'home_address', 'village', 'district', 'previous_school')},
            **{f'guardian_{name}': info.get(f'new_guardian-{name}', '') for name in
               ('full_name', 'relation', 'relation_other', 'student_relation_other', 'cnic', 'occupation', 'occupation_other', 'phone', 'phone2', 'whatsapp')},
            'guardian_mode': info['guardian_mode'], 'existing_guardian': info['guardian'],
            'guardian_student_relation': info.get('new_guardian-student_relation', 'Son'),
            'is_orphan': info.get('student-is_orphan', 'no'),
            'guardian_is_father': info.get('guardian_is_father', ''),
        }

    def scan(self, name='proof.pdf'):
        return SimpleUploadedFile(name, b'%PDF-1.4\n%%EOF', content_type='application/pdf')

    def picture(self):
        image = BytesIO()
        Image.new('RGB', (16, 16), 'white').save(image, format='PNG')
        return SimpleUploadedFile('picture.png', image.getvalue(), content_type='image/png')

    def documents(self, **changed):
        data = {
            'photo': changed.get('student-photo') or self.picture(),
            'parent_cnic_front': self.scan(), 'parent_cnic_back': self.scan(),
        }
        if 'student-character_certificate_file' in changed:
            data['character_certificate_file'] = changed['student-character_certificate_file']
        if changed.get('student-previous_school'):
            data['school_leaving_certificate_file'] = self.scan()
        return data

    def start_admission(self, **changed):
        response = self.client.post(reverse('students:admit'), {**self.basic(**changed), 'step': 1, 'action': 'next'})
        self.assertEqual(response.status_code, 302)
        return response.url

    def fees(self):
        return {
            'admission_fee': '1200.10', 'tuition_fee': '500.20', 'card_fee': '100.00', 'exam_fee': '50.50',
            'concession_amount': '100.25', 'concession_reason': 'School concession',
        }

    def finish_stages(self, url, **changed):
        stages = [
            (2, self.contact(**changed)),
            (3, {'home_address': 'Example address', 'is_hafiz_ul_quran': 'no', 'previous_school': changed.get('student-previous_school', ''), 'sibling_check': 'later',
                 'from_another_school': 'yes' if changed.get('student-previous_school') else 'no'}),
            (4, self.fees()),
        ]
        for step, values in stages:
            response = self.client.post(url, {'step': step, 'action': 'next', **values})
            self.assertEqual(response.status_code, 302, response.context['form'].errors if response.context else '')
            url = response.url
        return url

    def submit_admission(self, **changed):
        url = self.start_admission(**changed)
        url = self.finish_stages(url, **changed)
        response = self.client.post(url, {'step': 5, 'action': 'finalize', **self.documents(**changed)})
        self.assertEqual(response.status_code, 302)
        student = Student.objects.get(pk=int(response.url.strip('/').split('/')[-1]))
        status = changed.get('student-status')
        if status and status != Student.Status.ACTIVE:
            student.status = status
            student.save(update_fields=['status'])
        return student

    def test_admit_existing_and_inline_guardian_with_automatic_registration_and_rolls(self):
        response = self.client.get(reverse('students:admit'))
        self.assertContains(response, 'Student basic details')
        first = self.submit_admission()
        second = self.submit_admission(**{
            'student-first_name': 'Sara', 'student-gender': 'Female', 'guardian_mode': 'new', 'guardian': '',
            'new_guardian-full_name': 'Another Parent', 'new_guardian-cnic': '54321-2222222-2',
            'new_guardian-relation': 'Mother', 'new_guardian-phone': '03002222222', 'new_guardian-address': 'Test address',
        })
        self.assertEqual(first.registration_no, 'ALH-001-2026')
        self.assertEqual(second.registration_no, 'ALH-002-2026')
        self.assertNotEqual(first.registration_no, second.registration_no)
        self.assertEqual(first.guardian, self.guardian)
        self.assertEqual(second.guardian.cnic, '5432122222222')
        self.assertEqual(first.enrollments.get().roll_no, 1)
        self.assertEqual(second.enrollments.get().roll_no, 2)
        suggestion = self.client.get(reverse('students:suggested_roll'), {
            'year': self.year.pk, 'class': self.school_class.pk, 'section': self.section.pk,
        })
        self.assertEqual(suggestion.json(), {'roll_no': 3})
        self.assertEqual(AuditLog.objects.filter(action='Create', table_name='students_student').count(), 2)
        self.assertEqual(AuditLog.objects.filter(action='Create', table_name='students_studentenrollment').count(), 2)
        self.assertTrue(AuditLog.objects.filter(action='Create', table_name='students_guardian').exists())

    def test_duplicate_student_and_parent_names_block_contact_and_link_to_record(self):
        first = self.submit_admission()
        url = self.start_admission(**{'student-first_name': 'aLi', 'student-last_name': 'sAMPle'})
        payload = {
            **self.contact(**{'student-father_name': first.father_name.upper()}), 'step': 2, 'action': 'next',
        }
        response = self.client.post(url, payload)
        self.assertContains(response, 'A student with the same name and father or parent name already exists.')
        self.assertContains(response, reverse('students:profile', args=[first.pk]))
        self.assertEqual(Guardian.objects.count(), 1)
        self.assertEqual(Student.objects.filter(status='Active').count(), 1)
        self.assertEqual(StudentEnrollment.objects.count(), 1)

    def test_roll_and_enrollment_constraints_and_class_section_validation(self):
        first = self.submit_admission()
        wrong_section = self.client.post(reverse('students:admit'), {
            **self.basic(**{'student-first_name': 'Another', 'enrollment-section': self.other_section.pk}),
            'step': 1, 'action': 'next',
        })
        self.assertContains(wrong_section, 'Choose a section that belongs to the admission class')
        taken_roll = self.client.post(reverse('students:admit'), {
            **self.basic(**{'student-first_name': 'Another', 'enrollment-roll_no': 1}), 'step': 1, 'action': 'next',
        })
        self.assertContains(taken_roll, 'That roll number is already assigned')
        second = self.submit_admission(**{'student-first_name': 'Second'})
        placement = first.enrollments.get()
        with self.assertRaises(IntegrityError), transaction.atomic():
            StudentEnrollment.objects.filter(student=second).update(roll_no=placement.roll_no)
        with self.assertRaises(IntegrityError), transaction.atomic():
            StudentEnrollment.objects.create(student=first, academic_year=self.year, school_class=self.school_class,
                                             section=self.section, roll_no=99)
        with self.assertRaises(ProtectedError):
            first.delete()
        with self.assertRaises(ProtectedError):
            Student.objects.filter(pk=first.pk).delete()

    def test_profiles_show_current_and_historical_enrollment_and_directory_filters(self):
        student = self.submit_admission()
        past_year = AcademicYear.objects.create(
            year_name='2025-2026', start_date=date(2025, 7, 1), end_date=date(2026, 6, 30),
        )
        add = reverse('students:add_enrollment')
        response = self.client.post(add, {
            'student': student.pk, 'enrollment-academic_year': past_year.pk, 'enrollment-school_class': self.other_class.pk,
            'enrollment-section': self.other_section.pk, 'enrollment-roll_no': 9, 'enrollment-result': 'Promoted',
        })
        self.assertRedirects(response, reverse('students:enrollments'))
        placement = student.enrollments.get(academic_year=past_year)
        edit = reverse('students:edit_enrollment', args=[placement.pk])
        self.assertRedirects(self.client.post(edit, {
            'enrollment-academic_year': past_year.pk, 'enrollment-school_class': self.other_class.pk,
            'enrollment-section': self.other_section.pk, 'enrollment-roll_no': 8, 'enrollment-result': 'Promoted',
        }), reverse('students:enrollments'))
        history = self.client.get(reverse('students:profile_tab', args=[student.pk, 'history']))
        self.assertContains(history, '2025-2026')
        self.assertContains(history, '2026-2027')
        overview = self.client.get(reverse('students:profile', args=[student.pk]))
        self.assertEqual(overview.context['placement'].academic_year, self.year)
        directory = reverse('students:directory')
        for query in [student.registration_no, student.full_name, student.father_name, self.guardian.cnic, self.guardian.phone]:
            with self.subTest(query=query):
                self.assertEqual(list(self.client.get(directory, {'q': query}).context['page']), [student])
        result = self.client.get(directory, {'year': past_year.pk, 'section': self.other_section.pk,
                                             'school_class': self.other_class.pk, 'status': 'Active'})
        self.assertEqual(result.context['page'][0].visible_enrollments[0].roll_no, 8)
        self.assertEqual(list(self.client.get(directory, {'status': 'Left'}).context['page']), [])

    def test_siblings_are_automatic_by_guardian_and_manual_links_work_both_ways(self):
        student = self.submit_admission()
        automatic = self.submit_admission(**{'student-first_name': 'Sibling'})
        guardian = Guardian.objects.create(full_name='Relative Parent', cnic='5432122222222', phone='03002222222',
                                           address='Test address', relation='Other', relation_other='Guardian',
                                           student_relation='Nephew')
        manual = self.submit_admission(**{'student-first_name': 'Cousin', 'guardian': guardian.pk})
        tab = reverse('students:profile_tab', args=[student.pk, 'siblings'])
        self.assertContains(self.client.get(tab), automatic.full_name)
        self.assertEqual(self.client.get(tab).context['manual_siblings'], [])
        response = self.client.post(reverse('students:add_sibling', args=[student.pk]), {'sibling_student': manual.pk})
        self.assertRedirects(response, tab)
        self.assertContains(self.client.get(tab), manual.full_name)
        self.assertContains(self.client.get(reverse('students:profile_tab', args=[manual.pk, 'siblings'])), student.full_name)
        inverse = self.client.post(reverse('students:add_sibling', args=[manual.pk]), {'sibling_student': student.pk})
        self.assertContains(inverse, 'already linked')
        self.assertEqual(StudentSibling.objects.count(), 1)

    def test_guardian_interactions_are_scoped_sorted_and_audited(self):
        student = self.submit_admission()
        add = reverse('students:add_interaction', args=[self.guardian.pk])
        profile = reverse('students:guardian_profile', args=[self.guardian.pk])
        for kind, day in [('Visit', '10'), ('Complaint', '15')]:
            response = self.client.post(add, {
                'student': student.pk, 'interaction_type': kind, 'interaction_date': f'2026-11-{day}',
                'details': f'Private {kind.lower()}', 'status': 'Open',
            })
            self.assertRedirects(response, profile)
        complaint = GuardianInteraction.objects.get(interaction_type='Complaint')
        self.assertEqual(complaint.recorded_by, self.admin)
        self.assertEqual(self.client.get(profile).context['page'][0], complaint)
        status_url = reverse('students:interaction_status', args=[self.guardian.pk, complaint.pk])
        self.assertEqual(self.client.get(status_url).status_code, 405)
        self.assertRedirects(self.client.post(status_url, {'status': 'Resolved'}), profile)
        complaint.refresh_from_db()
        self.assertEqual(complaint.status, 'Resolved')
        self.assertTrue(AuditLog.objects.filter(action='Update', table_name='students_guardianinteraction').exists())
        self.assertFalse(AuditLog.objects.filter(new_value__contains='Private complaint').exists())

    def test_admin_edits_guardians_and_retires_student_by_status(self):
        student = self.submit_admission()
        guardian_url = reverse('students:edit_guardian', args=[self.guardian.pk])
        self.assertRedirects(self.client.post(guardian_url, {
            'full_name': self.guardian.full_name, 'cnic': self.guardian.cnic,
            'phone': '0000123456', 'relation': self.guardian.relation, 'address': self.guardian.address,
        }), reverse('students:guardian_profile', args=[self.guardian.pk]))
        self.guardian.refresh_from_db()
        self.assertEqual(self.guardian.phone, '0000123456')
        data = {key.removeprefix('student-'): value for key, value in self.admission().items()
                if key.startswith('student-')}
        response = self.client.post(reverse('students:edit_student', args=[student.pk]),
                                    {**data, 'guardian': self.guardian.pk, 'status': 'Left', 'is_orphan': 'no',
                                     'is_hafiz_ul_quran': 'no', 'from_another_school': 'no'})
        self.assertRedirects(response, reverse('students:profile', args=[student.pk]))
        student.refresh_from_db()
        self.assertEqual(student.status, 'Left')
        self.assertEqual(student.enrollments.count(), 1)
        self.assertTrue(AuditLog.objects.filter(action='Update', table_name='students_guardian').exists())
        self.assertTrue(AuditLog.objects.filter(action='Update', table_name='students_student').exists())

    def test_teacher_readonly_profiles_and_private_media(self):
        with TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media):
            content = BytesIO()
            Image.new('RGB', (32, 32), 'gray').save(content, format='PNG')
            image = SimpleUploadedFile('student.png', content.getvalue(), content_type='image/png')
            student = self.submit_admission(**{'student-photo': image})
            student.form_b = '5432111111111'
            student.save(update_fields=['form_b'])
            GuardianInteraction.objects.create(guardian=self.guardian, student=student, interaction_type='Complaint',
                                               interaction_date=date(2026, 11, 15), details='Private complaint')
            self.client.force_login(self.teacher)
            directory = self.client.get(reverse('students:directory'))
            self.assertContains(directory, student.full_name)
            self.assertNotContains(directory, 'New admission')
            self.assertNotContains(directory, 'Guardians &amp; Visits')
            profile = self.client.get(reverse('students:profile', args=[student.pk]))
            self.assertContains(profile, reverse('students:photo', args=[student.pk]))
            self.assertNotContains(profile, 'Edit student')
            self.assertNotContains(profile, student.form_b)
            guardian_tab = self.client.get(reverse('students:profile_tab', args=[student.pk, 'guardian']))
            self.assertContains(guardian_tab, self.guardian.phone)
            self.assertNotContains(guardian_tab, self.guardian.cnic)
            self.assertNotContains(guardian_tab, 'Private complaint')
            self.assertContains(self.client.get(reverse('students:print_profile', args=[student.pk])), 'Print / Save PDF')
            photo_url = reverse('students:photo', args=[student.pk])
            self.assertEqual(Client().get(photo_url).status_code, 302)
            photo = self.client.get(photo_url)
            self.assertEqual(photo['Content-Type'], 'image/png')
            self.assertEqual(b''.join(photo.streaming_content), content.getvalue())
            self.assertEqual(self.client.get(student.photo.url).status_code, 404)
            for route, args in [('admit', []), ('edit_student', [student.pk]), ('guardians', []),
                                ('guardian_profile', [self.guardian.pk]), ('add_interaction', [self.guardian.pk]),
                                ('enrollments', []), ('add_sibling', [student.pk])]:
                with self.subTest(route=route):
                    url = reverse(f'students:{route}', args=args)
                    self.assertEqual(self.client.get(url).status_code, 403)
                    self.assertEqual(self.client.post(url, {}).status_code, 403)

    def test_seed_creates_sample_data_once(self):
        output = StringIO()
        call_command('seed_phase2', stdout=output)
        call_command('seed_phase2', stdout=output)
        self.assertEqual(Guardian.objects.filter(cnic__startswith='DEMO').count(), 12)
        self.assertEqual(Student.objects.filter(registration_no__startswith='AHS-DEMO-').count(), 20)
        self.assertEqual(StudentEnrollment.objects.filter(academic_year=self.year).count(), 20)
        self.assertEqual(GuardianInteraction.objects.count(), 6)
        self.assertIn('Created 0 guardians, 0 students, 0 enrollments, 0 interactions.', output.getvalue())

    def test_registration_sequence_prefix_year_and_database_uniqueness(self):
        url = reverse('students:admit')
        response = self.client.get(url)
        self.assertEqual(response.context['form'].initial['registration_no'], f'ALH-001-{date.today().year}')
        self.assertTrue(response.context['form'].fields['registration_no'].disabled)
        first = self.submit_admission()
        self.assertEqual(first.registration_no, 'ALH-001-2026')
        SystemSettings.objects.filter(pk='RegNoPrefix').update(setting_value='CAMPUS')
        second = self.submit_admission(**{'student-first_name': 'Second'})
        self.assertEqual(second.registration_no, 'CAMPUS-002-2026')
        preview = self.client.get(reverse('students:registration_preview'), {'date': '2027-01-05'})
        self.assertEqual(preview.json()['registration_no'], 'CAMPUS-001-2027')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Student.objects.create(registration_no=first.registration_no, status='Draft')

    def test_required_markers_and_inline_father_sync(self):
        url = reverse('students:admit')
        html = self.client.get(url).content.decode()
        for field in ('first_name', 'gender', 'date_of_birth', 'admission_date', 'admission_class', 'section'):
            self.assertRegex(html, rf'<label for="id_{field}">[^<]+<span class="required-marker"')
        for field in ('last_name', 'gr_no', 'roll_no'):
            self.assertRegex(html, rf'<label for="id_{field}">[^<]+</label>')
        second = self.client.get(self.start_admission(**{'student-first_name': 'Marker Check'})).content.decode()
        for field in ('father_name', 'guardian_relation', 'guardian_cnic', 'guardian_full_name', 'guardian_phone'):
            self.assertRegex(second, rf'<label for="id_{field}">[^<]+<span class="required-marker"')
        for field in ('guardian_occupation', 'guardian_phone2', 'guardian_whatsapp'):
            self.assertRegex(second, rf'<label for="id_{field}">[^<]+</label>')
        student = self.submit_admission(**{
            'student-last_name': '', 'student-father_name': 'Synced Father', 'guardian_mode': 'new', 'guardian': '',
            'guardian_is_father': 'yes', 'new_guardian-full_name': '', 'new_guardian-relation': '',
            'new_guardian-cnic': '00000-1222221-0', 'new_guardian-phone': '03001223344',
            'new_guardian-occupation': 'Engineer', 'new_guardian-whatsapp': '03002223344',
            'new_guardian-address': 'Example address',
        })
        self.assertEqual(student.full_name, 'Ali')
        self.assertEqual(student.father_name, student.guardian.full_name)
        self.assertEqual(student.guardian.relation, 'Father')
        profile = self.client.get(reverse('students:profile', args=[student.pk]))
        self.assertContains(profile, 'Engineer')
        self.assertContains(profile, '03002223344')

    def test_five_step_draft_resume_fee_plan_and_letterhead(self):
        start = reverse('students:admit')
        directory = f'{reverse("students:directory")}?status=Draft'
        self.assertRedirects(self.client.post(start, {'step': 1, 'action': 'save', 'first_name': 'Draft name'}), directory)
        draft = AdmissionDraft.objects.get()
        edit = reverse('students:edit_draft', args=[draft.student_id])
        self.assertContains(self.client.get(directory), edit)
        teacher = Client()
        teacher.force_login(self.teacher)
        self.assertEqual(teacher.get(edit).status_code, 403)
        self.assertNotContains(teacher.get(directory), 'Draft name')
        self.assertFalse(StudentEnrollment.objects.exists())
        url = self.client.post(edit, {**self.basic(), 'action': 'next', 'step': 1}).url
        self.assertContains(self.client.get(url), '20% complete')
        self.assertRedirects(self.client.post(url, {'step': 2, 'action': 'save', 'father_name': 'Parent only'}), directory)
        self.assertContains(self.client.get(edit), 'Parent only')
        url = self.client.post(edit, {**self.contact(), 'step': 2, 'action': 'next'}).url
        school_form = self.client.get(url).context['form']
        self.assertFalse(school_form.fields['from_another_school'].required)
        self.assertFalse(school_form.fields['previous_school'].required)
        url = self.client.post(url, {'step': 3, 'action': 'next', 'sibling_check': 'later',
                                     'from_another_school': 'yes',
                                     'home_address': 'Present address', 'is_hafiz_ul_quran': 'yes',
                                     'remarks': 'Saved remarks'}).url
        SystemSettings.objects.update_or_create(setting_key='CardFee', defaults={'setting_value': '123.45'})
        self.assertEqual(self.client.get(url).context['form'].fields['card_fee'].initial, Decimal('123.45'))
        self.assertContains(self.client.post(url, {**self.fees(), 'concession_amount': '99999',
                                                 'step': 4, 'action': 'next'}), 'Concession cannot exceed')
        url = self.client.post(url, {**self.fees(), 'step': 4, 'action': 'next'}).url
        self.assertContains(self.client.get(url), '80% complete')
        rejected = self.client.post(url, {'step': 5, 'action': 'finalize'})
        self.assertEqual(set(rejected.context['form'].errors), {
            'parent_cnic_front', 'parent_cnic_back', 'character_certificate_file', 'school_leaving_certificate_file', 'photo',
        })
        self.assertRedirects(self.client.post(url, {
            'step': 5, 'action': 'save', 'parent_cnic_front': self.scan('Front scan.pdf'),
        }), directory)
        reopened = self.client.get(edit)
        self.assertContains(reopened, 'Front scan.pdf')
        self.assertEqual([row[2] for row in reopened.context['document_rows']],
                         ['Mandatory', 'Mandatory', 'Mandatory', 'Mandatory', 'Mandatory', 'Recommended', 'Optional', 'Optional'])
        result = self.client.post(edit, {'step': 5, 'action': 'finalize', 'parent_cnic_back': self.picture(),
                                        'character_certificate_file': self.scan(), 'school_leaving_certificate_file': self.scan(),
                                        'photo': self.picture()}, follow=True)
        self.assertContains(result, 'Congratulations!')
        self.assertContains(result, '1750.55')
        draft.student.refresh_from_db()
        self.assertEqual(draft.student.status, 'Active')
        self.assertEqual(draft.student.remarks, 'Saved remarks')
        self.assertTrue(draft.student.photo)
        self.assertEqual(draft.student.admission_fee_plan.total_admission_fee, Decimal('1750.55'))
        from fees.services import student_dues

        self.assertEqual(student_dues(draft.student_id), Decimal('1750.55'))
        for key, value in [('SchoolName', 'Test School'), ('Address', 'School Road'), ('Phone', '03123456789')]:
            SystemSettings.objects.update_or_create(setting_key=key, defaults={'setting_value': value})
        letterhead = self.client.get(reverse('students:admission_print', args=[draft.student_id]))
        for text in ('Test School', 'School Road', '03123456789', '12345-1111111-1', 'Parent CNIC back',
                     'Principal Signature &amp; Official Stamp', '1750.55'):
            self.assertContains(letterhead, text)
        back_image = reverse('students:admission_document', args=[draft.student_id, 'parent_cnic_back'])
        self.assertNotContains(letterhead, back_image)
        self.assertContains(letterhead, 'Attached Documents Checklist')
        self.assertContains(letterhead, '[✓] Attached')
        self.assertContains(letterhead, 'School Leaving Certificate')
        self.assertEqual(teacher.get(reverse('students:admission_print', args=[draft.student_id])).status_code, 403)
        self.assertNotContains(self.client.get(directory), edit)

    def test_strict_names_phones_and_cnic(self):
        basic = self.client.post(reverse('students:admit'), {
            **self.basic(), 'step': 1, 'action': 'next', 'first_name': 'Ali1',
        })
        self.assertContains(basic, 'Use letters, spaces, dots, or hyphens only.')
        url = self.start_admission()
        invalid = self.client.post(url, {
            'step': 2, 'action': 'next', 'guardian_mode': 'new', 'father_name': 'Parent!',
            'guardian_full_name': 'Guardian9', 'guardian_relation': 'Mother', 'guardian_cnic': '1234512345671',
            'guardian_phone': '0300123456', 'guardian_phone2': '030012345678',
            'guardian_whatsapp': '0300a234567', 'home_address': 'Address',
        })
        for field in ('father_name', 'guardian_full_name', 'guardian_cnic', 'guardian_phone', 'guardian_phone2', 'guardian_whatsapp'):
            self.assertIn(field, invalid.context['form'].errors)
        self.assertContains(invalid, 'Enter exactly 11 digits.')
        self.assertContains(invalid, 'Enter a CNIC in the format 12345-1234567-1.')

    def test_orphan_guardian_other_choices_and_hafiz_answer(self):
        url = self.start_admission()
        orphan = {'step': 2, 'action': 'next', 'is_orphan': 'yes', 'guardian_mode': 'new',
                  'father_name': 'Parent', 'guardian_cnic': '12345-1234567-1', 'guardian_phone': '03001234567'}
        incomplete = self.client.post(url, orphan)
        self.assertIn('guardian_full_name', incomplete.context['form'].errors)
        self.assertIn('guardian_relation', incomplete.context['form'].errors)
        custom = {**orphan, 'guardian_full_name': 'Guardian Name', 'guardian_relation': 'Other',
                  'guardian_student_relation': 'Other', 'guardian_occupation': 'Other'}
        response = self.client.post(url, custom)
        for field in ('guardian_relation_other', 'guardian_student_relation_other', 'guardian_occupation_other'):
            self.assertIn(field, response.context['form'].errors)
        url = self.client.post(url, {**custom, 'guardian_relation_other': 'Aunt',
                                     'guardian_student_relation_other': 'Niece', 'guardian_occupation_other': 'Tailor'}).url
        address = {'step': 3, 'action': 'next', 'home_address': 'New address', 'same_as_present': 'on',
                   'sibling_check': 'later'}
        self.assertIn('is_hafiz_ul_quran', self.client.post(url, address).context['form'].errors)
        url = self.client.post(url, {**address, 'is_hafiz_ul_quran': 'yes',
                                     'sports': 'Cricket, Swimming'}).url
        url = self.client.post(url, {'step': 4, 'action': 'next', **self.fees()}).url
        self.assertEqual(self.client.post(url, {'step': 5, 'action': 'finalize', **self.documents()}).status_code, 302)
        student = Student.objects.get(status=Student.Status.ACTIVE)
        self.assertTrue(student.is_orphan)
        self.assertTrue(student.is_hafiz_ul_quran)
        self.assertEqual(student.permanent_address, student.home_address)
        self.assertEqual(student.sports, 'Cricket, Swimming')
        self.assertEqual(student.guardian.relation_label, 'Aunt')
        self.assertEqual(student.guardian.student_relation_label, 'Niece')
        self.assertEqual(student.guardian.occupation_label, 'Tailor')

    def test_full_student_edit_updates_guardian_enrollment_fees_and_documents(self):
        student = self.submit_admission()
        edit = reverse('students:edit_student', args=[student.pk])
        self.assertContains(self.client.get(edit), 'Admission fee plan')
        values = {key.removeprefix('student-'): value for key, value in self.admission().items()
                  if key.startswith('student-')}
        values.update({
            'guardian': student.guardian_id, 'first_name': 'Ahmed', 'tehsil': 'Central', 'city': 'Lahore',
            'is_orphan': 'yes', 'is_hafiz_ul_quran': 'yes', 'hobbies_skills': 'Painting',
            'home_address': 'Updated address', 'same_as_present': 'on', 'sports': 'Tennis',
            'previous_school': 'Previous School', 'from_another_school': 'yes', 'edit_guardian': 'on',
            'contact-full_name': 'Corrected Father', 'contact-cnic': '12345-1111111-1',
            'contact-relation': 'Father', 'contact-student_relation': 'Son',
            'contact-occupation': 'Other', 'contact-occupation_other': 'Tailor',
            'contact-phone': '03001234567', 'contact-address': 'Updated guardian address',
            'edit_placement': 'on', 'placement-academic_year': self.year.pk,
            'placement-school_class': self.other_class.pk, 'placement-section': self.other_section.pk,
            'placement-roll_no': '12', 'placement-result': 'Pending', 'edit_fees': 'on',
            **{f'fees-{name}': value for name, value in self.fees().items()}, 'fees-tuition_fee': '600.20',
        })
        invalid = self.client.post(edit, values)
        self.assertIn('school_leaving_certificate_file', invalid.context['form'].errors)
        student.refresh_from_db()
        self.assertEqual(student.first_name, 'Ali')
        changed = self.client.post(edit, {
            **values, 'school_leaving_certificate_file': self.scan(), 'character_certificate_file': self.scan(),
            'photo': self.picture(), 'parent_cnic_back': self.picture(),
        })
        self.assertRedirects(changed, reverse('students:profile', args=[student.pk]))
        student.refresh_from_db()
        self.assertEqual(student.full_name, 'Ahmed Sample')
        self.assertEqual(student.father_name, 'Corrected Father')
        self.assertEqual(student.guardian.occupation_label, 'Tailor')
        self.assertEqual(student.permanent_address, 'Updated address')
        self.assertTrue(student.school_leaving_certificate_file)
        self.assertEqual(student.enrollments.get().roll_no, 12)
        self.assertEqual(student.admission_fee_plan.tuition_fee, Decimal('600.20'))
        for table in ('students_student', 'students_guardian', 'students_studentenrollment', 'students_admissionfeeplan'):
            self.assertTrue(AuditLog.objects.filter(action='Update', table_name=table).exists())

    def test_sibling_step_links_selected_students_with_a_different_guardian(self):
        sibling = self.submit_admission()
        url = self.start_admission(**{'student-first_name': 'New Student'})
        contact = self.contact(**{
            'guardian_mode': 'new', 'guardian': '', 'new_guardian-full_name': 'Another Parent',
            'new_guardian-relation': 'Mother', 'new_guardian-cnic': '12345-1234567-1',
            'new_guardian-phone': '03001234567',
        })
        url = self.client.post(url, {'step': 2, 'action': 'next', **contact}).url
        rejected = self.client.post(url, {'step': 3, 'action': 'next', 'sibling_check': 'yes', 'from_another_school': 'no'})
        self.assertContains(rejected, 'Select one or more siblings')
        url = self.client.post(url, {'step': 3, 'action': 'next', 'sibling_check': 'yes', 'siblings': [sibling.pk],
                                     'home_address': 'Present address', 'is_hafiz_ul_quran': 'no',
                                     'from_another_school': 'no', 'previous_school': 'Stale School',
                                     'character_certificate_received': 'on'}).url
        url = self.client.post(url, {'step': 4, 'action': 'next', **self.fees()}).url
        self.assertEqual(self.client.get(url).context['document_rows'][2][2], 'Optional')
        final = self.client.post(url, {'step': 5, 'action': 'finalize', **self.documents()}, follow=True)
        self.assertContains(final, 'Congratulations!')
        self.assertEqual(StudentSibling.objects.get().student, sibling)
        student = StudentSibling.objects.get().sibling_student
        self.assertEqual(student.previous_school, '')
        self.assertFalse(student.character_certificate_received)
        self.assertTrue(AuditLog.objects.filter(action='Create', table_name='students_studentsibling').exists())

    def test_document_whitelist_size_and_private_download(self):
        url = self.finish_stages(self.start_admission())
        attempt = {
            'step': 5, 'action': 'save',
            'parent_cnic_front': SimpleUploadedFile('fake.pdf', b'plain text', content_type='application/pdf'),
            'domicile_file': SimpleUploadedFile('big.pdf', b'%PDF-' + b'A' * (5 * 1024 * 1024)),
            'other_document_file': SimpleUploadedFile('fake.txt', b'%PDF-1.4\n%%EOF'),
        }
        response = self.client.post(url, attempt)
        self.assertContains(response, 'Choose a valid JPG, JPEG, PNG, or PDF.')
        self.assertContains(response, 'This file exceeds the 5 MB limit.')
        draft = AdmissionDraft.objects.get()
        self.assertFalse(draft.student.parent_cnic_front)
        self.client.post(url, {'step': 5, 'action': 'save', 'parent_cnic_front': self.scan()})
        draft.student.refresh_from_db()
        self.assertTrue(draft.student.parent_cnic_front.name.startswith('students/docs/'))
        download = reverse('students:admission_document', args=[draft.student_id, 'parent_cnic_front'])
        response = self.client.get(download)
        self.assertIn('attachment', response['Content-Disposition'])
        self.assertTrue(b''.join(response.streaming_content).startswith(b'%PDF-'))
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(download).status_code, 403)

    def test_finalize_rechecks_duplicates_and_discard_leaves_audit_history(self):
        url = self.finish_stages(self.start_admission())
        draft = AdmissionDraft.objects.get()
        other = Student.objects.create(
            first_name='ALI', last_name='SAMPLE', gender='Male', date_of_birth=date(2018, 1, 1),
            admission_date=date(2026, 11, 19), admission_class=self.school_class, guardian=self.guardian,
            father_name=self.guardian.full_name.upper(), home_address='Example address',
        )
        response = self.client.post(url, {'step': 5, 'action': 'finalize', **self.documents()})
        self.assertContains(response, reverse('students:profile', args=[other.pk]))
        self.assertFalse(StudentEnrollment.objects.filter(student=draft.student).exists())
        self.assertEqual(self.client.post(url, {'step': 5, 'action': 'discard'}).status_code, 302)
        draft.refresh_from_db()
        draft.student.refresh_from_db()
        self.assertTrue(draft.discarded)
        self.assertFalse(draft.student.photo)
        self.assertFalse(draft.student.parent_cnic_front)
        discarded = self.client.get(reverse('students:edit_draft', args=[draft.student_id]))
        self.assertContains(discarded, 'Draft discarded')
        self.assertTrue(AuditLog.objects.filter(action='Update', new_value__contains='draft_discarded').exists())

    def test_exit_preserves_placement_and_quick_log_stays_on_student(self):
        student = self.submit_admission(**{'student-gr_no': 'GR-765'})
        profile = reverse('students:profile', args=[student.pk])
        placement = student.enrollments.get()
        response = self.client.post(reverse('students:add_interaction', args=[self.guardian.pk]), {
            'source_student': student.pk, 'interaction_type': 'Complaint', 'interaction_date': '2026-11-19',
            'details': 'Follow up this week', 'status': 'Open',
        })
        self.assertRedirects(response, profile)
        self.assertEqual(student.interactions.get().details, 'Follow up this week')
        response = self.client.post(reverse('students:record_exit', args=[student.pk]), {
            'exit_date': '2026-11-19', 'exit_type': 'Migrated', 'reason': 'Family moved', 'new_school': 'Example School',
        })
        self.assertRedirects(response, profile)
        student.refresh_from_db()
        self.assertEqual(student.status, Student.Status.MIGRATED)
        self.assertEqual(student.enrollments.get().pk, placement.pk)
        self.assertEqual(StudentExit.objects.get(student=student).recorded_by, self.admin)
        self.assertContains(self.client.get(profile), 'Example School')
        self.assertEqual(list(self.client.get(reverse('students:directory'), {'q': 'GR-765', 'status': 'Migrated'})
                              .context['page']), [student])
        self.assertTrue(AuditLog.objects.filter(table_name='students_studentexit', action='Create').exists())

    def test_roster_counts_ghosts_staff_and_gr_filters(self):
        active_boy = self.submit_admission(**{'student-gr_no': 'GR-301'})
        self.submit_admission(**{'student-first_name': 'Second', 'student-gender': 'Female'})
        self.submit_admission(**{'student-first_name': 'Leaving', 'student-status': 'Left'})
        self.submit_admission(**{'student-first_name': 'Moving', 'student-status': 'Migrated'})
        Student.objects.create(first_name='Unplaced', gender=Student.Gender.MALE, date_of_birth=date(2018, 1, 1),
                               admission_date=date(2026, 11, 19), admission_class=self.school_class,
                               father_name='Parent', home_address='Address', guardian=self.guardian)
        staff_url = reverse('students:assign_staff', args=[self.year.pk, self.section.pk])
        response = self.client.post(staff_url, {'teacher': self.teacher.pk, 'head': self.admin.pk})
        self.assertEqual(response.status_code, 302)
        roster = reverse('students:roster')
        response = self.client.get(roster)
        self.assertEqual(response.context['school_strength'], 2)
        summary = next(row for _, section, row, _ in response.context['rows'] if section == self.section)
        self.assertEqual([summary[key] for key in ('active', 'boys', 'girls', 'left', 'migrated')], [2, 1, 1, 1, 1])
        self.assertEqual(next(row for _, section, row, _ in response.context['rows'] if section is None)['ghost'], 1)
        self.assertContains(response, 'Teacher · teacher')
        self.assertEqual(list(self.client.get(roster, {'q': 'GR-301'}).context['page']), [active_boy])
        self.client.force_login(self.teacher)
        self.assertEqual(self.client.get(roster).status_code, 403)

    def test_certificate_upload_and_word_export(self):
        with TemporaryDirectory() as media, self.settings(MEDIA_ROOT=media):
            image = BytesIO()
            Image.new('RGB', (44, 44), 'gray').save(image, format='PNG')
            photo = SimpleUploadedFile('photo.png', image.getvalue(), content_type='image/png')
            certificate = SimpleUploadedFile('certificate.pdf', b'%PDF-1.4\n%%EOF', content_type='application/pdf')
            student = self.submit_admission(**{
                'student-gr_no': 'BOOK-102', 'student-character_certificate_file': certificate, 'student-photo': photo,
                'student-previous_school': 'Previous School',
            })
            self.assertTrue(student.character_certificate_received)
            self.assertTrue(student.character_certificate_file.name.startswith('students/certificates/'))
            download = self.client.get(reverse('students:certificate', args=[student.pk]))
            self.assertIn('attachment', download['Content-Disposition'])
            self.assertTrue(b''.join(download.streaming_content).startswith(b'%PDF-'))
            self.assertTrue(AuditLog.objects.filter(action='Print', new_value__contains='Character certificate download').exists())
            filename = reverse('students:word_profile', args=[student.pk])
            export = self.client.get(filename)
            self.assertIn('.docx', export['Content-Disposition'])
            document = Document(BytesIO(b''.join(export.streaming_content)))
            self.assertAlmostEqual(document.sections[0].page_width, Mm(210), delta=1000)
            self.assertAlmostEqual(document.sections[0].page_height, Mm(297), delta=1000)
            self.assertEqual(len(document.inline_shapes), 1)
            values = [cell.text for table in document.tables for row in table.rows for cell in row.cells]
            self.assertIn('BOOK-102', values)
            self.assertIn(student.registration_no, values)
            self.assertTrue(AuditLog.objects.filter(action='Print', table_name='students_student',
                                                    new_value__contains='"Word"').exists())
            self.client.force_login(self.teacher)
            self.assertEqual(self.client.get(reverse('students:certificate', args=[student.pk])).status_code, 403)
