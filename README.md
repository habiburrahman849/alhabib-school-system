# Al-Habib School System

## Phase 1 foundation

The portal runs locally with Django 6.1.3 and PostgreSQL. The interface uses local CSS and JavaScript, system fonts, and inline SVG icons. Its timezone is `Asia/Karachi`.

### Set up and run

Run these commands in PowerShell on the machine hosting PostgreSQL.

```powershell
Set-Location D:\School\alhabib_school
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py seed_phase1
.\venv\Scripts\python.exe manage.py check
.\venv\Scripts\python.exe manage.py runserver
```

If your local database differs from the project's existing configuration, set `SCHOOL_DB_NAME`, `SCHOOL_DB_USER`, `SCHOOL_DB_PASSWORD`, `SCHOOL_DB_HOST`, and `SCHOOL_DB_PORT` as needed before running the commands.

The seed command fills in missing settings and classes while preserving existing values and display orders. It creates a sample July–June academic year only when the calendar is empty. With an existing calendar, pick the current year in **Academics → Academic Years**. Review the sample fees and academic defaults under **System Settings**.

### Test Admin and Teacher sign-ins

Use an existing Django superuser or school Admin. If you need a first Admin, run this in a second PowerShell window from the project folder and follow the password prompts.

```powershell
Set-Location D:\School\alhabib_school
.\venv\Scripts\python.exe manage.py createsuperuser --username principal
```

1. Open [the local portal](http://127.0.0.1:8000/) and sign in with the Admin account. Check **Principal Overview**, switch to **Accountant**, then open **System & Security → Users & Roles**.
2. Choose **Create user**. Enter a username such as `teacher_demo`, select **Teacher**, and set a temporary password. Use a private browser window to sign in as that Teacher. The portal prompts for a new password and then opens **My Dashboard**.
3. As the Teacher, open [Academic Years directly](http://127.0.0.1:8000/academics/years/) and check for the access-denied page. Sign out and use the new password to sign back in.
4. To verify lockout, sign out of the Teacher account and enter the wrong password five times. The portal locks the account. As Admin, use **Users & Roles → Activate** to unlock it. **Reset password** sets a temporary password and requires another change at the next sign-in.

Run the automated tests with PostgreSQL running and a database user that can create test databases.

```powershell
.\venv\Scripts\python.exe manage.py test
```

### Code layout

| Location | Purpose |
| --- | --- |
| `config/settings.py`, `config/urls.py` | Portal settings, routing, login, and the 403 page |
| `accounts/` | Authentication, role checks, dashboards, account management, settings, audit log, and notifications |
| `academics/` | Academic forms, lists, status actions, and current-year class-subject assignments |
| `academics/migrations/0002_phase1_status_and_current_year.py` | Adds section and mapping status and enforces at most one current year |
| `templates/`, `static/school/` | Page templates, shared layout, icons, styles, and sidebar behavior |
| `accounts/management/commands/seed_phase1.py` | Repeatable seed command |
| `accounts/tests.py`, `academics/tests.py` | Automated workflow tests |

Existing sections and class-subject mappings start active after migration. When switching the current year, mappings from the previous year stay saved under that year. The Audit Log records sign-ins and changes made through the school portal and the seed command. Use the school portal for everyday administration.
