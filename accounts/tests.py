from django.contrib.auth.models import User
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import AuditLog, Notification, SystemSettings, UserProfile


PASSWORD = 'Initial$School4821'
NEW_PASSWORD = 'Replaced$School7573'


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class SchoolAccessTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_superuser('principal', password=PASSWORD)
        cls.teacher = User.objects.create_user('teacher1', password=PASSWORD, is_staff=True)
        UserProfile.objects.create(user=cls.teacher, role='Teacher')

    def sign_in(self, user, password=PASSWORD):
        return self.client.post(reverse('school_login'), {'username': user.username, 'password': password})

    def test_admin_login_dashboard_and_audit(self):
        self.assertContains(self.client.get(reverse('school_login')), 'Sign in')
        response = self.sign_in(self.admin)
        self.assertRedirects(response, reverse('accounts:dashboard'), fetch_redirect_response=False)
        self.assertRedirects(self.client.get(reverse('accounts:dashboard')), reverse('accounts:principal'))
        self.assertContains(self.client.get(reverse('accounts:accountant')), 'Accountant Overview')
        self.assertContains(self.client.get(reverse('accounts:users')), 'Users &amp; Roles')
        self.assertContains(self.client.get(reverse('accounts:settings')), 'PromotionMinPercentage')
        self.assertEqual(UserProfile.objects.get(user=self.admin).role, 'Admin')
        self.assertTrue(AuditLog.objects.filter(user=self.admin, action='Login').exists())
        audit = self.client.get(reverse('accounts:audit_log'), {'q': 'principal', 'action': 'Login'})
        self.assertEqual([event.action for event in audit.context['page']], ['Login'])

    def test_teacher_dashboard_and_admin_routes_return_403(self):
        self.sign_in(self.teacher)
        self.assertRedirects(self.client.get(reverse('accounts:dashboard')), reverse('accounts:teacher_dashboard'))
        dashboard = self.client.get(reverse('accounts:teacher_dashboard'))
        self.assertContains(dashboard, 'My Dashboard')
        self.assertNotContains(dashboard, 'System &amp; Security')
        self.assertContains(self.client.get(reverse('accounts:teacher_placeholder', args=['attendance']), follow=True),
                            'Check In / Check Out')
        for route, args in [
            ('accounts:principal', []), ('accounts:accountant', []), ('accounts:users', []),
            ('accounts:settings', []), ('accounts:audit_log', []), ('accounts:admin_placeholder', ['finance']),
            ('academics:home', []), ('academics:list', ['years']), ('admin:index', []),
        ]:
            with self.subTest(route=route):
                response = self.client.get(reverse(route, args=args))
                self.assertContains(response, 'This page is restricted', status_code=403)

    def test_login_counter_resets_on_success_then_fifth_failure_locks(self):
        self.sign_in(self.teacher, 'wrong')
        self.sign_in(self.teacher)
        profile = self.teacher.profile
        profile.refresh_from_db()
        self.assertEqual(profile.failed_login_count, 0)
        self.client.post(reverse('logout'))
        for attempt in range(4):
            self.assertContains(self.sign_in(self.teacher, 'wrong'), 'incorrect')
        self.assertContains(self.sign_in(self.teacher, 'wrong'), 'locked after five failed attempts')
        self.assertContains(self.sign_in(self.teacher), 'locked after five failed attempts')
        profile.refresh_from_db()
        self.teacher.refresh_from_db()
        self.assertEqual(profile.failed_login_count, 5)
        self.assertFalse(self.teacher.is_active)

    def test_created_users_must_change_password_and_admin_can_reset(self):
        self.sign_in(self.admin)
        url = reverse('accounts:create_user')
        for username, role in [('new-teacher', 'Teacher'), ('new-admin', 'Admin')]:
            data = {'username': username, 'role': role, 'password1': PASSWORD, 'password2': PASSWORD}
            self.assertRedirects(self.client.post(url, data), reverse('accounts:users'))
            user = User.objects.get(username=username)
            self.assertEqual(user.profile.role, role)
            self.assertTrue(user.profile.must_change_password)
            self.assertTrue(AuditLog.objects.filter(user=self.admin, action='Create', table_name='auth_user',
                                                    record_id=str(user.pk)).exists())

        teacher = User.objects.get(username='new-teacher')
        teacher_client = Client()
        change = reverse('accounts:password_change')
        signin = teacher_client.post(reverse('school_login'), {'username': teacher.username, 'password': PASSWORD})
        self.assertRedirects(signin, change)
        self.assertRedirects(teacher_client.get(reverse('accounts:notifications')), change)
        self.assertRedirects(teacher_client.get(reverse('admin:index')), change)
        self.assertContains(teacher_client.post(change, {
            'old_password': PASSWORD, 'new_password1': PASSWORD, 'new_password2': PASSWORD,
        }), 'Choose a different password')
        self.assertRedirects(teacher_client.post(change, {
            'old_password': PASSWORD, 'new_password1': NEW_PASSWORD, 'new_password2': NEW_PASSWORD,
        }), reverse('accounts:dashboard'), fetch_redirect_response=False)
        self.assertEqual(teacher_client.get(reverse('accounts:teacher_dashboard')).status_code, 200)
        self.assertFalse(UserProfile.objects.get(user=teacher).must_change_password)

        reset = reverse('accounts:reset_password', args=[teacher.pk])
        self.assertRedirects(self.client.post(reset, {'password': PASSWORD}), reverse('accounts:users'))
        self.assertNotIn('_auth_user_id', teacher_client.get(reverse('school_login')).client.session)
        teacher.refresh_from_db()
        self.assertTrue(teacher.check_password(PASSWORD))
        self.assertTrue(teacher.profile.must_change_password)
        self.assertFalse(AuditLog.objects.filter(new_value__contains=PASSWORD).exists())

    def test_reactivation_unlocks_and_mutations_require_post(self):
        self.teacher.is_active = False
        self.teacher.save(update_fields=['is_active'])
        self.teacher.profile.failed_login_count = 5
        self.teacher.profile.save(update_fields=['failed_login_count'])
        self.sign_in(self.admin)
        url = reverse('accounts:set_user_active', args=[self.teacher.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertRedirects(self.client.post(url, {'active': 'true'}), reverse('accounts:users'))
        self.teacher.refresh_from_db()
        self.assertTrue(self.teacher.is_active)
        self.assertEqual(self.teacher.profile.failed_login_count, 0)
        self.assertRedirects(self.client.post(url, {'active': 'false'}), reverse('accounts:users'))
        self.teacher.refresh_from_db()
        self.assertFalse(self.teacher.is_active)
        self.assertEqual(self.client.get(reverse('admin:auth_user_delete', args=[self.teacher.pk])).status_code, 403)

    def test_settings_validate_and_audit_changes(self):
        self.sign_in(self.admin)
        url = reverse('accounts:edit_setting', args=['PeriodMinutes'])
        self.assertContains(self.client.post(url, {'value': '0'}), 'greater than or equal to 1')
        self.assertRedirects(self.client.post(url, {'value': '35'}), reverse('accounts:settings'))
        self.assertRedirects(self.client.post(url, {'value': '45'}), reverse('accounts:settings'))
        self.assertEqual(SystemSettings.objects.get(pk='PeriodMinutes').setting_value, '45')
        event = AuditLog.objects.get(action='Update', table_name='accounts_systemsettings', record_id='PeriodMinutes')
        self.assertIn('35', event.old_value)
        self.assertIn('45', event.new_value)

    def test_notifications_are_private_and_marking_read_is_audited(self):
        own = Notification.objects.create(to_user=self.teacher, title='Teacher announcement')
        private = Notification.objects.create(to_user=self.admin, title='Private admin announcement')
        self.sign_in(self.teacher)
        url = reverse('accounts:notifications')
        response = self.client.get(url)
        self.assertContains(response, own.title)
        self.assertNotContains(response, private.title)
        self.assertContains(response, '1 unread notification')
        self.assertEqual(self.client.post(reverse('accounts:mark_read', args=[private.pk])).status_code, 404)
        mark_read = reverse('accounts:mark_read', args=[own.pk])
        self.assertEqual(self.client.get(mark_read).status_code, 405)
        self.assertRedirects(self.client.post(mark_read), url)
        self.client.post(mark_read)
        self.assertContains(self.client.get(url), '0 unread notifications')
        self.assertEqual(AuditLog.objects.filter(user=self.teacher, action='Update',
                                                 table_name='accounts_notification').count(), 1)
