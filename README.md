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

## Phase 2 students, guardians, and enrollments

In PowerShell, run these commands from the project folder. The students migration is checked into the project, so `makemigrations students` should report no changes.

```powershell
Set-Location D:\School\alhabib_school
.\venv\Scripts\python.exe -m pip install Pillow==13.0.0
.\venv\Scripts\python.exe -m pip install python-docx
.\venv\Scripts\python.exe manage.py makemigrations
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py test
.\venv\Scripts\python.exe manage.py runserver
```

### Optional sample data

Run these commands on a development or demo database before starting the server. The Phase 2 command adds 12 fictional guardians, 20 enrolled students, and six interactions. It uses the current year, creates a sample section where needed, and can be run again without duplicating the sample records.

```powershell
.\venv\Scripts\python.exe manage.py seed_phase1
.\venv\Scripts\python.exe manage.py seed_phase2
```

### Verify the workflows

1. As an Admin, open **Students → Admissions & Directory → New admission** and complete the five steps. The wizard shows the academic year and a suggested roll number. Leaving the roll number blank assigns the next available number when the admission is finalized.
2. Use **Save as Draft** at any step, then reopen the record from **Drafts**. Before finalizing, upload the front and back of the parent or guardian CNIC and a student photo. Transfers require both the Character Certificate and the School Leaving Certificate. The Form B scan is recommended. Final submission shows the registration number, roll number, fee plan, and printable school letterhead.
3. Try the same student and father or parent name with different capitalization, or use an existing registration number. The wizard blocks the duplicate and links to the matching record.
4. From **Guardians & Visits**, open a guardian, log an interaction, and mark it resolved. From **Enrollments**, add a placement for another year or edit an existing one.
5. As a Teacher, open the directory and a student profile. The profile is read-only. Drafts, identity scans, and guardian visits are restricted to Admin accounts.

Use **Record exit** on a student profile to capture the date and reason while retaining enrollments and sibling links. Django’s built-in admin shows the student models as read-only and the school portal handles edits and audits. Photos and certificate scans live in the local `media/` folder. Certificate downloads require an Admin account. Back up `media/` with the school database.

Registration numbers follow `ALH-001-2026` using the admission date’s year. Change **RegNoPrefix** in System Settings to set the school reference for future admissions. The yearly sequence continues across prefix changes, and previously issued numbers stay as recorded.

New admission scans accept JPG, JPEG, PNG, or PDF up to 5 MB. Uploaded files stay with the draft between visits. **Cancel** leaves the draft available. **Discard draft** removes it from the directory and clears staged files while retaining an audit record.

Open **Edit student** from a student profile to update details and documents, or to update the shared guardian record, admission enrollment, fee plan, and manual sibling links. A change to the previous school requires both transfer certificates. The A4 admission form prints the passport-size photo and an attachment checklist.

The admission fee plan stores the admission, tuition, card, and exam fees plus any concession. Total payable is the combined fees minus the concession. Final admission creates the initial invoices through Phase 4, and the cashier records any payment separately through the student fee account.

Under **Class Strength & Roster**, use **Assign staff** to select a teacher or head for a section and academic year. Total school strength counts active enrollments for the selected year across the school. Section totals reflect the student’s current status. Active students without an enrollment for the selected year appear as Ghost under their admission class in an Unassigned row.

| Location | Phase 2 changes |
| --- | --- |
| `students/models.py`, `students/migrations/`, `students/admin.py` | Student records, exits, staff assignments, constraints, and Django admin registration |
| `students/forms.py`, `students/views.py`, `students/urls.py`, `students/services.py`, `students/locking.py` | Admissions, duplicate checks, profiles, guardians, enrollment, and auditing |
| `accounts/navigation.py`, `accounts/views.py`, `config/settings.py`, `config/urls.py` | Portal navigation, routing, and media settings |
| `templates/students/`, `static/students/`, `templates/school/base.html` | Directory, admission, profiles, print styling, and offline interactions |
| `students/roster.py`, `students/exports.py`, `accounts/migrations/0002_registration_settings.py` | Class strength, Word export, and registration settings |
| `students/management/commands/seed_phase2.py`, `students/tests.py` | Demo data and PostgreSQL workflow coverage |

## Phase 3 staff, assignments, attendance, and holidays

```powershell
Set-Location D:\School\alhabib_school
.\venv\Scripts\python.exe manage.py makemigrations
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py test
.\venv\Scripts\python.exe manage.py runserver
```

On a demo database with a current academic year, use the following command to add fictional staff, assignments, and attendance. Rerunning it preserves existing records. Run `seed_phase1` first if the demo database still needs its initial academics setup.

```powershell
.\venv\Scripts\python.exe manage.py seed_phase3
```

1. As an Admin, open **Staff & Attendance → Staff Directory → Add staff**. Final submission requires a passport-size photo, both sides of the CNIC, and a CV for every staff type. **Save as Draft** is available on every step, and **Drafts** resumes both new records and pending edits to existing staff. Open **Attachments** on the staff profile to view or download saved files.
2. To create an account during setup, select **Yes** under **Create Portal Login Account?**. The confirmation screen displays the generated temporary password once. Teachers receive teacher access. Other staff can use their own dashboard and notifications. Existing Teacher accounts can still be linked from the staff profile.
3. Open **Print Profile** from the confirmation screen or staff profile to print the A4 school letterhead with the passport photo, document checklist, and Principal’s signature and stamp box.
4. Under **Teacher Assignments**, add a class, section, subject, and year assignment. Set the section’s head teacher there to show that name in **Students → Class Strength & Roster**.
5. As the linked Teacher, use **Check In** and **Check Out** on My Dashboard or My Attendance. Those pages show your own attendance and classes.
6. As an Admin, use **Attendance Board** to record or correct staff attendance. Enter a reason for each correction. **Hours Ranking** counts Present and Late records on working days. Add school holidays under **Holidays**.

The migration adds a 09:00 late cutoff and six expected working hours per day when those settings are missing. Saturdays count as working days. Sundays and recorded holidays are excluded from ranking and absence alerts.

For automatic jobs, use Windows Task Scheduler on the school server with the host set to Pakistan Standard Time. Set **Program/script** to `D:\School\alhabib_school\venv\Scripts\python.exe` and **Start in** to `D:\School\alhabib_school`. Use the same PostgreSQL configuration as the portal.

| Arguments | Daily trigger | Result |
| --- | --- | --- |
| `manage.py close_open_attendance` | 23:30 Karachi time | Adds a missing check-out remark for Admin review |
| `manage.py send_absent_alert` | After the school's daily check-in window | Sends one in-app summary per Admin on working days when teachers have missing attendance records |

## Phase 4 fees, receipts, and cash ledger

```powershell
Set-Location D:\School\alhabib_school
.\venv\Scripts\python.exe manage.py makemigrations
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py seed_phase4 --defaults-only
.\venv\Scripts\python.exe manage.py test
.\venv\Scripts\python.exe manage.py runserver
```

Run `.env\Scripts\python.exe manage.py seed_phase4` on a demo database to include the inactive sample bank account along with the standard fee heads and expense categories.

1. Under **Fees & Finance → Fee Setup & Concessions**, set a recurring fee amount and due day for each class and academic year. Tuition recurs by default. Exam and admission charges are one-time by default. Approved concessions apply to new invoices within their month range.
2. Under **Monthly Invoices & Dues**, select a month in the current academic year and generate invoices. Repeating generation preserves existing invoices and their amounts. The equivalent command is `.env\Scripts\python.exe manage.py generate_invoices --month 2026-11`. Omit `--month` to use the current month.
3. For admissions made before Phase 4, open the student’s **Fee account → Generate admission invoices** to bring over the saved fee plan. The plan concession is applied in order to admission, tuition, card, and exam fees until it is used up. Monthly billing skips a fee head already billed by that student’s admission plan for the same month.
4. Use **Collect Fee & Receipts** to find a student and select invoices for full or partial payment. Bank and online payments require an active bank account. The A4 receipt shows each payment and the remaining balance at the time it was recorded.
5. Use **Cash Ledger** to review bank balances, cash in hand, and the cash-basis trial balance, or to manage bank accounts. Expenses and salary payments post automatically to the ledger. Cancelling a receipt, expense, or salary payment requires a reason and records a separate reversal. Payroll can retain only one record per staff member and month, including cancelled payments.

## Phase 5 exams, weekly tests, marks, results, and rankings

```powershell
Set-Location D:\School\alhabib_school
.\venv\Scripts\python.exe -m pip install pandas==3.1.1 numpy==2.5.5
.\venv\Scripts\python.exe manage.py makemigrations
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py seed_phase5
.\venv\Scripts\python.exe manage.py test
.\venv\Scripts\python.exe manage.py runserver
```

1. Under **Exams & Documents → Exams & Schedule**, add an exam and schedule each subject by class. Use **Grading Scale** to review or edit the percentage bands. `seed_phase5` installs an A+ to F scale when no grade bands are configured.
2. Teachers use **Weekly Tests & Marks → My Marks** or **My Weekly Tests** to open a section they are assigned to teach. Each student entry accepts a score or an absence. Saving weekly marks completes the matching test assignment.
3. Finalize the exam to publish results and lock marks and schedules. Class and section ranks use the two-decimal percentage, and equal percentages share a rank. A failed subject or an absence produces a failing result. Finalization includes every student with a recorded mark or absence. A remaining blank scheduled subject counts as zero and fails. The Students profile shows the latest finalized term result, or the latest weekly result when a term result is unavailable.
4. Generate weekly tests for the current academic year under **Weekly Tests**. Weeks begin on Monday. The last working day is the due date, with Sundays and holidays excluded. The default weekly total and pass mark are 20 and 8. The **Weekly Leaderboard** shows three students ordered by total marks as a percentage of the available marks for their recorded tests. Students with absences on every recorded test are excluded. Equal percentages share rank.
5. Under **Teacher Rankings**, select a month and calculate the rankings. The score averages two available percentages equally. Attendance hours are compared with expected hours on eligible working days, capped at 100%. Test completion is the percentage of assignments due that have been completed. Current-month figures run through today.

The jobs are also available as management commands. Run or schedule each command from the project directory using the school server's local timezone. All three commands write a summary to the Audit Log.

```powershell
.\venv\Scripts\python.exe manage.py generate_weekly_tests
.\venv\Scripts\python.exe manage.py mark_missed_weekly_tests
.\venv\Scripts\python.exe manage.py calculate_teacher_rankings
```

## Phase 6 documents, discipline, and promotion

```powershell
Set-Location D:\School\alhabib_school
.\venv\Scripts\python.exe manage.py makemigrations
.\venv\Scripts\python.exe manage.py migrate
.\venv\Scripts\python.exe manage.py test
.\venv\Scripts\python.exe manage.py runserver
```

1. In **Exams & Documents → Issue Documents & Override**, find the student and select the document. Pending dues block the Student Card, Mark Sheet / DMC, and Roll Number Slip. To issue one of these with dues, enter the override reason and attach the Principal’s written permission as a PDF, JPG, or PNG of up to 5 MB.
2. The first request for a chargeable document creates an invoice when needed. Collect that fee through **Fees & Finance** and then issue the document. The charge is reused for that document type and enrollment. A Student Card fee already included in admission is reused. The defaults are PKR 100 for the card and PKR 200 for Bonafide, Character, and Transfer Certificates. The migration preserves prices explicitly configured through System Settings.
3. Reprint from **Document Issue Log**. The print layout is A4. Admin downloads for written permission are available from the issue history. The permission files live under the project’s `private_media/permissions/` directory. Back up the private files with the school database.
4. Teachers use **Discipline → Propose Discipline Case** for their assigned sections. Admins verify, reject, or resolve cases under **Discipline & Fines**. Verification posts an approved positive fine to the student’s fee account once.
5. In **Promotion Wizard**, choose the year, class, and finalized Final Term exam. A passing result at or above the configured minimum suggests Promoted. The default is 40%. Set up the next academic year and destination sections in Academics before approving. Approval assigns the next available roll number. A Detained student’s next enrollment is in the same class.
6. Record an exit from the student profile. In **Exit / Migration Log**, open the linked Transfer Certificate or issue one for that exit.

## Phase 7 periods and timetable

From PowerShell in the project directory, with PostgreSQL running and a database user allowed to create test databases:

```powershell
Set-Location D:\School
.\.venv\Scripts\python.exe manage.py makemigrations
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py test
.\.venv\Scripts\python.exe manage.py runserver
```

Under **Academics → Timetable**, configure periods and assign lessons using teacher assignments. The database prevents teacher and class clashes. Teachers can view their own timetable under **My Timetable**.

## Phases 8 and 9 reports and dashboards

With PostgreSQL running, use PowerShell in the project directory:

```powershell
Set-Location D:\School
.\.venv\Scripts\python.exe -m pip install openpyxl
.\.venv\Scripts\python.exe manage.py makemigrations
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py test
.\.venv\Scripts\python.exe manage.py runserver
```

The report engine also requires `pandas`. Reports and comparison charts are available to administrators under **Reports**. Plotly is bundled locally for offline use.
