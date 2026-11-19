from django.urls import reverse

from .access import school_role


ACADEMICS = (
    ('Academic Years', 'years'), ('Classes', 'classes'), ('Sections', 'sections'),
    ('Subjects', 'subjects'), ('Class-Subject Mapping', 'class-subjects'),
)


def link(label, route, *args, phase=''):
    return {'label': label, 'url': reverse(route, args=args), 'phase': phase}


def school_navigation(request):
    if not request.user.is_authenticated:
        return {}
    role = school_role(request.user)
    notice = link('Notifications', 'accounts:notifications')
    system_tabs = [
        link('Users', 'accounts:users'), link('Settings', 'accounts:settings'),
        link('Audit Log', 'accounts:audit_log'),
    ]
    dashboard_tabs = [
        link('Principal', 'accounts:principal'), link('Accountant', 'accounts:accountant'),
    ]
    if role == 'Admin':
        groups = [
            ('Dashboards', 'dashboard', [
                link('Principal Overview', 'accounts:principal'),
                link('Accountant Overview', 'accounts:accountant'),
            ]),
            ('Academics', 'book', [link(label, 'academics:list', slug) for label, slug in ACADEMICS]),
            ('Students', 'users', [
                link('Admissions & Directory', 'students:directory'),
                link('Enrollments', 'students:enrollments'),
                link('Guardians & Visits', 'students:guardians'),
                link('Class Strength & Roster', 'students:roster'),
            ]),
            ('Staff & Attendance', 'clock', [
                link('Staff Directory', 'staff:directory'),
                link('Teacher Assignments', 'staff:assignments'),
                link('Attendance Board', 'attendance:board'),
                link('Hours Ranking', 'attendance:ranking'),
                link('Holidays', 'attendance:holidays'),
            ]),
            ('Fees & Finance', 'wallet', link('Fees & Finance', 'accounts:admin_placeholder', 'finance', phase='Phase 4')),
            ('Exams & Documents', 'file', link('Exams & Documents', 'accounts:admin_placeholder', 'exams', phase='5–6')),
            ('System & Security', 'shield', [
                link('Users & Roles', 'accounts:users'), link('System Settings', 'accounts:settings'),
                link('Audit Log', 'accounts:audit_log'), notice,
            ]),
        ]
    elif role == 'Teacher':
        groups = [
            ('My Dashboard', 'dashboard', link('My Dashboard', 'accounts:teacher_dashboard')),
            ('Students', 'users', link('Students', 'students:directory')),
            ('Attendance', 'clock', [link('Check In / Check Out', 'attendance:mine')]),
            ('Academics', 'book', [link('My Classes', 'staff:my_assignments')]),
            ('Weekly Tests & Marks', 'file', link('Weekly Tests & Marks', 'accounts:teacher_placeholder', 'marks', phase='Phase 5')),
            ('Notifications', 'bell', notice),
        ]
    else:
        groups = [
            ('My Dashboard', 'dashboard', link('My Dashboard', 'staff:portal')),
            ('Notifications', 'bell', notice),
        ]
    path = request.path
    student_directory = reverse('students:directory')
    student_admin_pages = tuple(reverse(f'students:{key}') for key in ('enrollments', 'guardians', 'roster'))
    staff_directory = reverse('staff:directory')
    assignments_url = reverse('staff:assignments')
    section_heads = f'{staff_directory}sections/'
    board_url = reverse('attendance:board')
    board_subpages = tuple(reverse(f'attendance:{key}') for key in ('ranking', 'holidays', 'mine'))
    navigation = []
    for label, icon, entries in groups:
        grouped = isinstance(entries, list)
        items = entries if grouped else [entries]
        for item in items:
            item['active'] = path.startswith(item['url'])
            if item['url'] == student_directory and path.startswith(student_admin_pages):
                item['active'] = False
            if item['url'] == staff_directory and path.startswith((assignments_url, section_heads)):
                item['active'] = False
            if item['url'] == assignments_url and path.startswith(section_heads):
                item['active'] = True
            if item['url'] == board_url and path.startswith(board_subpages):
                item['active'] = False
        navigation.append((label, icon, items, grouped, any(item['active'] for item in items)))
    for tab in system_tabs + dashboard_tabs:
        tab['active'] = path.startswith(tab['url'])
    return {
        'school_role': role, 'school_navigation': navigation,
        'unread_count': request.user.notifications.filter(is_read=False).count(),
        'system_tabs': system_tabs, 'dashboard_tabs': dashboard_tabs,
    }
