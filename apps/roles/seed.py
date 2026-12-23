"""Seed catalogue of permissions + default Admin role. Idempotent."""

from .models import Permission, Role


def _writes(module, base, noun):
    """Add / edit / delete rows for a resource whose *reads are open*.

    The Master Data reference lists (states, cities, academic years,
    degrees, courses, semesters, batches, subjects, classrooms, time
    slots) are readable by any authenticated user by design — they feed
    dropdowns across the app. They therefore carry no `.view` key: one
    would be a checkbox that changes nothing, which is worse than no
    checkbox at all. See `apps.master.views._ListCreateBase`.
    """
    return [
        (module, f"{base}.add", f"Add {noun}"),
        (module, f"{base}.edit", f"Edit {noun}"),
        (module, f"{base}.delete", f"Deactivate {noun}"),
    ]


def _crud(module, base, noun):
    """Four granular CRUD permission rows for a resource.

    Mirrors the `perm_base` mechanism in `apps.accounts.permissions.HasPerm`,
    which maps HTTP method -> {view, add, edit, delete}.
    """
    return [
        (module, f"{base}.view", f"View {noun}"),
        (module, f"{base}.add", f"Add {noun}"),
        (module, f"{base}.edit", f"Edit {noun}"),
        (module, f"{base}.delete", f"Delete {noun}"),
    ]


# Permission catalogue. Add new entries as new modules ship.
CATALOGUE = [
    # Module A — Authentication & Access Control
    # Module 11 — Admin
    #
    # `accounts.user.edit` used to cover assigning roles, assigning
    # campuses, setting is_staff and resetting anyone's password — i.e.
    # a holder could grant themselves Admin or take over a superuser
    # account. Those three are carved out; what remains is the ordinary
    # profile edit its label describes.
    #
    # Campus assignment matters beyond this module: nearly every
    # `*_all_campuses` scope in the app falls back to `user.campuses`.
    ("accounts", "accounts.user.view", "See the user list and open a user"),
    ("accounts", "accounts.user.add", "Add a user"),
    ("accounts", "accounts.user.edit", "Edit a user's name, email and active status"),
    ("accounts", "accounts.user.delete", "Deactivate a user"),
    ("accounts", "accounts.user.assign_roles", "Assign roles to a user"),
    ("accounts", "accounts.user.assign_campuses", "Assign campuses to a user"),
    ("accounts", "accounts.user.reset_password", "Reset another user's password"),
    # Admin > Legacy Archive (2026-12-15): personal data of the whole old ERP.
    ("accounts", "accounts.legacy_archive", "Download archived data of the old ERP"),

    ("roles", "roles.role.view", "See roles and the permission catalogue"),
    ("roles", "roles.role.add", "Create a role"),
    ("roles", "roles.role.edit", "Edit a role's permissions"),
    ("roles", "roles.role.delete", "Delete a role"),
    # `audit.log.view` dropped: the auth / data-change log endpoints are
    # superuser-only in code and the key was never checked, so it was a
    # checkbox that did nothing. There is no UI for them either.

    # Module B — Lead Management / CRM
    *_crud("master", "master.campus", "campuses"),
    # RESTRICTIVE key (2026-12-06): a role holding it sees only the
    # campuses assigned on the user's account (User.campuses) — in every
    # campus list / picker (`/campuses/`, `/campuses/options/`) AND in
    # every campus-scoped data list: the `*.view_all_campuses` keys and
    # the campus-wide `*.view_all` ones read as not held
    # (accounts.permissions.role_has / CAMPUS_WIDE_KEYS). No campuses
    # assigned ⇒ empty. Superusers are never narrowed. Excluded from the
    # Admin role on purpose (see RESTRICTIVE_KEYS).
    ("master", "master.campus.view_own_only", "View only own campus"),
    *_crud("master", "master.program", "programs"),
    *_crud("master", "master.source", "lead sources"),

    # Module 2 — Leads
    #
    # One key per action a counsellor can take. Outreach, application
    # fee and application-form control used to share a single
    # `leads.communication.log` key; they are separate now so a
    # counsellor can log a call without also being able to blast bulk
    # SMS or declare fees received.
    ("leads", "leads.lead.view", "See leads assigned to me"),
    ("leads", "leads.lead.view_all", "See every lead, not just mine"),
    ("leads", "leads.lead.create", "Add a new lead"),
    ("leads", "leads.lead.edit", "Edit a lead's details"),
    ("leads", "leads.lead.view_history", "See a lead's status history timeline"),
    ("leads", "leads.lead.reassign", "Reassign a lead to another counsellor"),
    ("leads", "leads.lead.change_status", "Move a lead to a different status"),
    ("leads", "leads.lead.promote", "Convert a lead into a student"),

    ("leads", "leads.communication.log", "Log a call or message against a lead"),
    ("leads", "leads.send.fee_link", "Send the fee payment link to a lead"),
    ("leads", "leads.send.application_link", "Send the application form link to a lead"),
    ("leads", "leads.send.welcome", "Send the welcome message to a lead"),
    ("leads", "leads.bulk_message.send", "Send a bulk message to many leads at once"),

    ("leads", "leads.application_fee.record", "Record the application fee as paid"),
    ("leads", "leads.application_fee.clear", "Undo a recorded application fee"),
    ("leads", "leads.application_form.lock", "Close and re-open a student's application form"),

    ("leads", "leads.followup.view", "See follow-ups on a lead"),
    ("leads", "leads.followup.add", "Add a follow-up to a lead"),
    ("leads", "leads.followup.edit", "Edit a follow-up"),
    ("leads", "leads.followup.delete", "Delete a follow-up"),
    # Follow-up Report page (legacy followupreport.php), 2026-11-30. Rows
    # inside it are scoped like All Leads (own leads unless view_all).
    ("leads", "leads.followup.report", "See the Follow-up Report under Leads"),

    # Module C — Employee Management / HR
    *_crud("master", "master.institute", "institutes"),
    *_writes("master", "master.university", "universities"),
    *_writes("master", "master.state", "states"),
    *_writes("master", "master.city", "cities"),
    # Module 7 — HR
    #
    # Departments and Designations share one key set: both are small HR
    # reference lists maintained by the same person, so splitting them
    # would double the checkboxes without adding real control. Their
    # reads used to be open to any authenticated user.
    #
    # Employee documents (contracts, ID proofs, qualifications) carry
    # their own keys rather than riding on `employees.employee.edit`,
    # matching the Students module.
    ("employees", "employees.master.view", "See departments and designations"),
    ("employees", "employees.master.add", "Add a department or designation"),
    ("employees", "employees.master.edit", "Edit a department or designation"),
    ("employees", "employees.master.delete", "Deactivate a department or designation"),

    ("employees", "employees.employee.view", "See the employee list and open an employee"),
    ("employees", "employees.employee.view_all_campuses", "See employees from every campus, not just mine"),
    ("employees", "employees.employee.view_sensitive", "See an employee's personal, family and address details"),
    ("employees", "employees.employee.manage_deleted", "See and manage soft-deleted employees"),
    ("employees", "employees.employee.create", "Add an employee"),
    ("employees", "employees.employee.add_in_any_campus", "Add an employee outside my campus scope"),
    ("employees", "employees.employee.edit", "Edit an employee's details"),
    ("employees", "employees.employee.change_status", "Activate or deactivate an employee"),
    ("employees", "employees.employee.delete", "Soft-delete an employee"),
    ("employees", "employees.employee.provision_portal", "Create an employee's portal login"),
    ("employees", "employees.employee.id_card", "Download an employee's ID card"),

    ("employees", "employees.document.view", "See an employee's documents"),
    ("employees", "employees.document.add", "Upload a document for an employee"),
    ("employees", "employees.document.delete", "Delete an employee's document"),

    # Module D — Leaves
    # Module 8 — Leaves
    #
    # Applying is always for yourself: the on-behalf-of path is gone, so
    # there is no key for it. Approving and rejecting are separate in
    # both the leave and comp-off flows; being the applicant's manager
    # still authorises deciding their request with no key at all.
    #
    # Withdraw / cancel / holidays are deliberately absent — they were
    # dropped in the legacy PHP port and are not being re-added.
    ("leaves", "leaves.type.view", "See leave types"),
    ("leaves", "leaves.type.add", "Add a leave type"),
    ("leaves", "leaves.type.edit", "Edit a leave type"),
    ("leaves", "leaves.type.delete", "Deactivate a leave type"),

    ("leaves", "leaves.allocation.view", "See leave allocations"),
    ("leaves", "leaves.allocation.view_all_campuses", "See leave allocations for every campus, not just mine"),
    ("leaves", "leaves.allocation.add", "Allocate leave to employees"),
    ("leaves", "leaves.allocation.delete", "Delete an unconsumed allocation"),

    ("leaves", "leaves.application.view_all", "See every employee's leave applications"),
    ("leaves", "leaves.application.approve_any", "Approve any leave, not just my team's"),
    ("leaves", "leaves.application.reject_any", "Reject any leave, not just my team's"),

    ("leaves", "leaves.compoff.view_all", "See every employee's comp-off applications"),
    ("leaves", "leaves.compoff.approve_any", "Approve any comp-off, not just my team's"),
    ("leaves", "leaves.compoff.reject_any", "Reject any comp-off, not just my team's"),

    ("leaves", "leaves.report.view", "See the leave report for my campuses"),
    ("leaves", "leaves.report.view_all", "See the leave report for every campus"),
    ("leaves", "leaves.report.delete", "Delete a leave application"),

    # Module E.1 — Admissions + new masters
    *_writes("master", "master.academicyear", "academic years"),
    *_writes("master", "master.degree", "degrees"),
    # Legacy `course_master` = "Program year". The permission key keeps
    # its original name so existing role assignments keep working.
    *_writes("master", "master.course", "program years"),
    *_writes("master", "master.semester", "semesters"),
    *_writes("master", "master.batch", "batches"),
    # Subject ↔ program/semester/instructor mapping (legacy
    # `instur_program_sem_sub`). Reads are open like the other pickers.
    *_writes("master", "master.curriculum", "curriculum mappings"),

    # Module 3.1 — Admission › Students
    #
    # `admissions.student.edit` used to cover transfers, the registration
    # number, remarks, portal-password resets and the handbook email. It
    # is narrowed here to ordinary profile fields; every other action has
    # its own key.
    ("admissions", "admissions.student.create", "Add a student (from a promoted lead)"),
    ("admissions", "admissions.student.view", "See the students list and open a student"),
    ("admissions", "admissions.student.view_all_campuses", "See students from every campus, not just mine"),
    ("admissions", "admissions.student.view_sensitive", "See personal, family and address details"),
    ("admissions", "admissions.student.view_education", "See a student's education history"),
    ("admissions", "admissions.student.view_attendance", "See a student's attendance summary"),
    ("admissions", "admissions.student.view_fees", "See the fees section on a student's page"),

    ("admissions", "admissions.student.edit", "Edit a student's basic details"),
    ("admissions", "admissions.student.transfer", "Move a student to another institute, campus, program or course"),
    ("admissions", "admissions.student.set_registration_no", "Set or change a student's registration number"),
    ("admissions", "admissions.student.view_remarks", "Read admin remarks on a student"),
    ("admissions", "admissions.student.add_remark", "Add an admin remark to a student"),
    ("admissions", "admissions.student.dropout", "Mark a student as Dropout (with remarks)"),
    ("admissions", "admissions.student.reactivate", "Re-activate a dropped-out student"),

    ("admissions", "admissions.student.promote", "Promote students to the next batch or semester"),
    ("admissions", "admissions.student.send_credentials", "Send portal credentials and reset the student's password"),
    ("admissions", "admissions.student.send_handbook", "Email the student handbook"),
    ("admissions", "admissions.student.id_card", "Download a student's ID card (single or whole batch)"),

    ("admissions", "admissions.document.view", "See a student's documents"),
    ("admissions", "admissions.document.add", "Upload a document for a student"),
    ("admissions", "admissions.document.delete", "Delete a student's document"),

    ("admissions", "admissions.enrollment.view", "See a student's enrolments"),
    ("admissions", "admissions.enrollment.add", "Enrol a student into a batch"),
    ("admissions", "admissions.enrollment.edit", "Edit an enrolment"),
    ("admissions", "admissions.enrollment.send_undertaking", "Email the Fee Payment Schedule PDF to a student"),

    # Module E.2 — Fees
    *_crud("master", "master.feetemplate", "fee templates"),

    # Module 3.2 — Admission › Fee Collection
    #
    # `fees.receipt.view` remains the door to the whole module (see
    # `apps.fees.permissions.FeeAccessPolicy`) and `view_all` remains the
    # campus scope for every list in it — including the day's collection
    # totals. The keys below carve up what used to ride on that gate:
    # installment reads, other fees and the balance figure.
    ("fees", "fees.receipt.view", "See fee receipts (required for any fee screen)"),
    ("fees", "fees.receipt.view_all", "See fee data from every campus, not just mine"),
    ("fees", "fees.receipt.create", "Record a fee payment"),
    ("fees", "fees.receipt.edit", "Correct a posted receipt"),
    ("fees", "fees.receipt.cancel", "Cancel a posted receipt"),

    ("fees", "fees.installment.view", "See a student's installment schedule"),
    ("fees", "fees.installment.add", "Add installments to a fee plan"),
    ("fees", "fees.installment.edit", "Edit an installment's amount or due date"),
    ("fees", "fees.installment.delete", "Delete an installment"),

    ("fees", "fees.otherfee.view", "See ad-hoc other fees"),
    ("fees", "fees.otherfee.add", "Add an ad-hoc other fee"),
    ("fees", "fees.otherfee.delete", "Delete an ad-hoc other fee"),

    ("fees", "fees.balance.view", "See a student's fee balance"),
    ("fees", "fees.feelink.send", "Email a student the pay link for their next installment"),
    ("fees", "fees.concession.request", "Raise a concession request"),
    ("fees", "fees.concession.approve", "Approve or reject concession requests"),

    # Module 3.3 / 3.4 — Admission › Fee Reports + Concession Reports.
    # Deliberately one key per page rather than per action: both pages
    # only read the fee endpoints above, which already enforce their own
    # permissions and campus scope. These gate the menu entry and page.
    ("fees", "fees.report.view", "See the Fee Reports page"),
    ("fees", "fees.concession_report.view", "See the Concession Reports page"),

    # Module F — Lead Management Hardening
    # Keys keep the historical `pool` name so existing role grants on
    # deployed tenants survive the move to a flat counsellor list.
    ("leads", "leads.pool.view", "See the counsellor list"),
    ("leads", "leads.pool.add", "Make an employee a counsellor"),
    ("leads", "leads.pool.edit", "Edit counsellors (order, pause)"),
    ("leads", "leads.pool.delete", "Remove a counsellor"),
    ("leads", "leads.escalation.receive", "Receive alerts about overdue hot leads"),

    # Email Inbox — leads read from leads@ over IMAP (apps/leads/mail_*.py)
    ("leads", "leads.mail.view", "See the Email Inbox (lead emails and what became of them)"),
    ("leads", "leads.mail.manage", "Retry, ignore or hand-create leads from the Email Inbox; fetch now"),
    ("leads", "leads.mail.rules", "Edit email routing rules (sender → source / campus / parser)"),

    # Lead reports — split so revenue and staff rankings are not on the
    # same checkbox as a duplicate-phone count.
    ("leads", "leads.report.funnel", "See the conversion funnel, summary and time-per-stage"),
    ("leads", "leads.report.leaderboard", "See the counsellor leaderboard"),
    ("leads", "leads.report.revenue", "See course-wise enrolments and revenue"),
    ("leads", "leads.report.quality", "See lost-lead and duplicate reports"),

    # Entrance Exams (Leads pipeline)
    ("leads", "leads.exam.create", "Create and edit entrance exams"),
    ("leads", "leads.exam.publish", "Publish, close and map entrance exams"),
    ("leads", "leads.exam.review", "Review short-answer exam responses"),
    ("leads", "leads.exam.view_all", "See every entrance exam, not just mine"),
    ("leads", "leads.exam.edit_any", "Edit anyone's entrance exam"),
    ("leads", "leads.exam.delete_any", "Delete anyone's entrance exam"),
    ("leads", "leads.exam.view_lead_attempts", "See a lead's entrance-exam attempts"),
    # Notifications has a NotificationTemplate model and a seeding
    # command, but no urls.py, no views.py, and is not mounted in
    # config/urls.py — so `notifications.template.*` and
    # `notifications.dispatch.view` were five checkboxes with nothing
    # behind them. Re-add them alongside the API if a templates admin
    # screen is ever built.

    # Module G.1 — Course Scheduling
    *_writes("master", "master.subject", "subjects"),
    *_writes("master", "master.classroom", "classrooms"),
    *_writes("master", "master.timeslot", "time slots"),
    # Module 5 — Slot
    #
    # The timetable used to be readable by any logged-in user
    # (`ScheduleAccess` allowed every GET); staff now need
    # `schedule.view`. Students and instructors still reach their own
    # sessions through /schedule/me, which stays ungated.
    #
    # The role editor lists these under their own "Timetable" section
    # (see `groupPermissionsMatrix` in the web app), not under Academics.
    # `publish` (Publish Timetable page) and `view_calendar` (Calendar
    # page) were split off `add` and `view` so each Timetable sidebar
    # entry can be granted on its own.
    ("academics", "academics.schedule.view", "See the timetable list"),
    ("academics", "academics.schedule.view_calendar", "See the timetable calendar"),
    ("academics", "academics.schedule.view_all", "See the timetable for every campus, not just mine"),
    ("academics", "academics.schedule.add", "Create a single slot (New Slot)"),
    ("academics", "academics.schedule.publish", "Publish a weekly timetable"),
    ("academics", "academics.schedule.edit", "Edit a scheduled slot"),
    ("academics", "academics.schedule.delete", "Cancel or permanently delete a scheduled slot / timetable"),
    ("academics", "academics.schedule.override_conflict", "Publish a slot despite a classroom clash"),

    # Module G.2 — Attendance
    # Module 6.2 — Academics > Attendance
    #
    # The slot roster used to be readable by any authenticated user, and
    # the batch report accepted plain campus membership in place of a
    # permission. Both are closed here. An instructor keeps implicit
    # rights over their OWN slot (view roster, mark, freeze) without
    # holding any of these keys.
    ("academics", "academics.attendance.view_roster", "See a slot's attendance roster"),
    ("academics", "academics.attendance.mark",
     "Mark attendance for ANY slot (admin override — the assigned faculty "
     "can always mark their own class without this; do not give to Faculty / HOD)"),
    ("academics", "academics.attendance.edit_frozen", "Edit attendance after it is frozen"),
    ("academics", "academics.attendance.notify_absent", "(Legacy) Absence alerts now go out automatically after marking"),
    ("academics", "academics.attendance.freeze", "Freeze and unfreeze attendance"),
    ("academics", "academics.attendance.view_report", "See attendance reports"),
    ("academics", "academics.attendance.view_instructor_log", "See the per-instructor teaching log"),
    ("academics", "academics.attendance.view_all_campuses", "See attendance reports for every campus, not just mine"),
    # Module 6.3 — Academics > Batch Report
    #
    # The roster returns each student's personal, family and address
    # details for a whole batch at once, which bypassed
    # `admissions.student.view_sensitive`. It is now a separate key AND
    # the sensitive columns are withheld unless the caller also holds
    # that Students-module permission.
    ("academics", "academics.batch_report.view", "See the batch list and headcounts"),
    ("academics", "academics.batch_report.view_roster", "See a batch's full student roster"),
    ("academics", "academics.batch_report.view_all_campuses", "See batches from every campus, not just mine"),
    # Module 6.4 — Academics > Closing Report
    #
    # Unlike the Batch Report roster this sheet carries no personal
    # contact data — just name, application id, attendance % and the
    # three editable award columns — so it needs no `view_sensitive`
    # interaction. Campus scoping matches the other Academics reports.
    ("academics", "academics.closing_report.view", "See a batch's closing report"),
    ("academics", "academics.closing_report.view_all_campuses", "See closing reports for every campus, not just mine"),
    ("academics", "academics.closing_report.edit", "Edit awards, portfolio and remarks on a closing report"),

    # Module G.3 — Assignments + Marks
    # Module 4 — LMS
    #
    # The assignment and lesson lists used to be open to any logged-in
    # user, and their campus scope was borrowed from
    # `academics.schedule.view_all`. Both now carry their own keys.
    # Owners keep implicit rights over what they created — the keys
    # below govern other people's work.
    ("academics", "academics.assignment.view", "See assignments"),
    ("academics", "academics.assignment.view_all_campuses", "See assignments from every campus, not just mine"),
    ("academics", "academics.assignment.create", "Create and edit my own assignments"),
    ("academics", "academics.assignment.edit_any", "Edit anyone's assignment"),
    ("academics", "academics.assignment.delete_any", "Delete anyone's assignment"),
    ("academics", "academics.assignment.view_submissions", "See student submissions on any assignment"),
    ("academics", "academics.assignment.grade", "Grade a submission on any assignment"),

    ("academics", "academics.lesson.view", "See lesson plans"),
    ("academics", "academics.lesson.view_all", "See lesson plans from every campus, not just mine"),
    ("academics", "academics.lesson.create", "Create and edit my own lesson plans"),
    ("academics", "academics.lesson.edit_any", "Edit anyone's lesson plan"),
    ("academics", "academics.lesson.delete_any", "Delete anyone's lesson plan"),
    ("academics", "academics.lesson.reopen", "Reopen an approved lesson plan for another round of review"),

    ("academics", "academics.marks.view", "See marks"),
    ("academics", "academics.marks.enter", "Enter and edit draft marks"),
    ("academics", "academics.marks.edit_published", "Edit marks after they are published"),
    ("academics", "academics.marks.publish", "Publish marks to students"),
    ("academics", "academics.marks.unpublish", "Retract published marks"),
    ("academics", "academics.marks.view_all_campuses", "See and enter marks for every campus, not just mine"),
    # Transcript + marks card (2026-11-30): the on-screen transcript and
    # each printed document are separate keys, and all three are campus-
    # scoped like marks (`academics.marks.view_all_campuses` lifts it).
    # Deliberately on no baseline role — granted per role from the Roles
    # page to the few people who issue these documents.
    ("academics", "academics.transcript.view_any", "See a student's transcript on screen (own campuses)"),
    ("academics", "academics.transcript.view_drafts", "Include unpublished marks in transcripts"),
    ("academics", "academics.transcript.download", "Download a student's Academic Transcript PDF (own campuses)"),
    ("academics", "academics.marks_card.download", "Download a student's Marks Card PDF (own campuses)"),

    # Module G.5 — Certificates + Alumni
    # Module 6.5 — Academics > Records (Certificates + Alumni)
    #
    # Graduating a student is neither an enrolment edit nor a
    # certificate issue, so it gets its own key — the per-enrolment and
    # whole-batch endpoints previously disagreed about which permission
    # they wanted. Rejecting a request is split from issuing it.
    ("academics", "academics.certificate.view_all", "See every student's certificates"),
    ("academics", "academics.certificate.view_all_campuses", "See certificates from every campus, not just mine"),
    ("academics", "academics.certificate.request_for_others", "Raise a certificate request for a student"),
    ("academics", "academics.certificate.issue", "Issue a certificate"),
    ("academics", "academics.certificate.reject", "Reject a certificate request"),
    ("academics", "academics.certificate.override_eligibility", "Issue a certificate that fails the eligibility check"),
    ("academics", "academics.certificate.graduate", "Graduate a student and create their alumni record"),
    ("academics", "academics.alumni.view_all", "See every alumni record"),
    ("academics", "academics.alumni.view_all_campuses", "See alumni from every campus, not just mine"),
    ("academics", "academics.alumni.edit", "Edit any alumni record"),
    ("academics", "academics.alumni.old_records", "Search old alumni records of the old ERP"),

    # Module G.4 — Online Tests
    ("academics", "academics.test.view", "See tests"),
    ("academics", "academics.test.view_all", "See everyone's tests, not just mine"),
    ("academics", "academics.test.create", "Create and edit my own tests"),
    ("academics", "academics.test.publish", "Publish, close and map anyone's test"),
    ("academics", "academics.test.review", "Review short-answer responses on anyone's test"),
    ("academics", "academics.test.edit_any", "Edit anyone's test"),
    ("academics", "academics.test.delete_any", "Delete anyone's test"),

    # Module H — Auditor / Reports
    # Faculty daily report — auditors get read-only visibility of every
    # faculty's report here. Filling one's OWN report lives under the
    # Dashboard module (dashboard.daily_report.submit) instead.
    ("audit", "audit.faculty_daily.view_all", "See every faculty daily report"),
    ("audit", "audit.faculty_daily.edit_any", "Edit anyone's faculty daily report"),
    ("audit", "audit.faculty_daily.delete_any", "Delete anyone's faculty daily report"),
    # Admin daily report — auditors get read-only view of everyone's here;
    # filling one's OWN lives under Dashboard (dashboard.admin_daily.submit).
    ("audit", "audit.admin_daily.view_all", "See every admin daily report"),
    ("audit", "audit.admin_daily.edit_any", "Edit anyone's admin daily report"),
    ("audit", "audit.admin_daily.delete_any", "Delete anyone's admin daily report"),
    # Both daily reports freeze month-wise once the month is over. An
    # employee asks to unlock a month, their reporting manager approves,
    # and this key lets an admin grant (and revoke) the access window.
    ("audit", "audit.daily_report.unlock",
     "Grant edit access to a frozen daily-report month (after manager approval)"),
    # Audit > Periodic Reports (Course-End + Batch-Mentor).
    #
    # Neither report could be edited or deleted by anyone, including
    # superusers — there were no PATCH / DELETE endpoints at all, so a
    # typo was permanent. The *_any keys back the new endpoints.
    #
    # Approving and returning-for-rework are split: sending a report
    # back to its author is a different act from signing it off.
    ("audit", "audit.course_end.view_all", "See every module end report"),
    ("audit", "audit.course_end.submit", "Submit a module end report"),
    ("audit", "audit.course_end.approve", "Approve a module end report"),
    ("audit", "audit.course_end.return", "Return a module end report for rework"),
    ("audit", "audit.course_end.edit_any", "Edit anyone's module end report"),
    ("audit", "audit.course_end.delete_any", "Delete anyone's module end report"),

    ("audit", "audit.batch_mentor.view_all", "See every batch-mentor report"),
    ("audit", "audit.batch_mentor.submit_for_others", "Submit a batch-mentor report for a batch I don't mentor"),
    ("audit", "audit.batch_mentor.edit_any", "Edit anyone's batch-mentor report"),
    ("audit", "audit.batch_mentor.delete_any", "Delete anyone's batch-mentor report"),
    # Review marker (2026-12-02): the dashboard counts filled reports
    # awaiting review for holders of this key; "Mark as reviewed" clears.
    ("audit", "audit.batch_mentor.review", "Mark a batch-mentor report as reviewed (dashboard count)"),
    # Zero-Hour report — filled under Academics, reviewed under Audit.
    # Module 6.6 — Academics > 0-Hour Form
    #
    # Filling and reading are split across two modules by design: this
    # key covers your OWN reports (Academics), while
    # `audit.zero_hour.view_all` gives auditors read-only sight of
    # everyone's (Audit). Editing or deleting someone else's report used
    # to require a superuser account; the *_any keys make it delegable.
    ("academics", "academics.zero_hour.submit", "Fill in and edit my own 0-Hour reports"),
    ("academics", "academics.zero_hour.delete", "Delete my own 0-Hour report"),
    ("academics", "academics.zero_hour.edit_any", "Edit anyone's 0-Hour report"),
    ("academics", "academics.zero_hour.delete_any", "Delete anyone's 0-Hour report"),
    ("audit", "audit.zero_hour.view_all", "View all 0-Hour reports"),
    ("audit", "audit.zero_hour.review", "Mark a 0-Hour report as reviewed (dashboard count)"),
    ("audit", "audit.zero_hour.reopen", "Reopen a reviewed 0-Hour report for edit (reviewed reports are locked)"),
    # Audit > Feedback.
    #
    # Student feedback is anonymous to the instructor — the API exposes
    # only aggregates (see `audit.report.instructor_feedback`). This key
    # is what de-anonymises it, so the label says so rather than reading
    # like an ordinary list permission.
    ("audit", "audit.feedback.view_all", "See student feedback with the student's name attached"),
    ("audit", "audit.feedback.edit_any", "Edit anyone's student feedback"),
    ("audit", "audit.feedback.delete_any", "Delete anyone's student feedback"),

    # Faculty Feedback (2026-11-30): given by the HOD on a faculty member,
    # read by the audit team. The faculty member never sees it. Replaced
    # the self-appraisal keys (audit.self_appraisal.*).
    ("audit", "audit.faculty_feedback.submit", "Give quarterly feedback on a faculty member (HOD)"),
    ("audit", "audit.faculty_feedback.view_own", "See the faculty feedback I have given"),
    ("audit", "audit.faculty_feedback.view_all", "See every faculty feedback entry (audit team)"),
    ("audit", "audit.faculty_feedback.review", "Record auditor remarks on faculty feedback"),
    ("audit", "audit.faculty_feedback.edit_any", "Edit anyone's faculty feedback"),
    ("audit", "audit.faculty_feedback.delete_any", "Delete anyone's faculty feedback"),
    # Audit > Flags & Stars.
    #
    # One key covers both polarities: raising a flag (a compliance
    # concern) and awarding a star (recognition) are the same grant, and
    # `view` shows both lists.
    #
    # Nothing could previously be edited or removed, by anyone — a flag
    # raised against the wrong colleague stayed on their record forever,
    # and a star is by design never resolved. The *_any keys back the
    # new detail endpoint.
    ("audit", "audit.compliance.view", "See flags and stars raised against staff"),
    ("audit", "audit.compliance.flag", "Raise a flag or award a star"),
    ("audit", "audit.compliance.resolve", "Resolve a compliance flag"),
    ("audit", "audit.compliance.edit_any", "Edit anyone's flag or star"),
    ("audit", "audit.compliance.delete_any", "Delete anyone's flag or star"),
    # Audit > Fee Receipts Export (2026-11-14): every fee receipt as a
    # Tally receipt-voucher row, student / program / campus-wise.
    ("audit", "audit.fee_export", "Download fee receipts as Tally receipt vouchers"),
    # Audit > Dashboards — one key used to open all five. The
    # per-instructor feedback summary and the live-faculty tracker are
    # views of a named colleague's activity, so they carry their own
    # keys (same reasoning as `academics.attendance.view_instructor_log`
    # and `leads.report.leaderboard`).
    ("audit", "audit.report.consolidated", "See the consolidated monthly and batch-progression dashboards"),
    ("audit", "audit.report.live_faculty", "See live faculty tracking and timetable adherence"),
    ("audit", "audit.report.instructor_feedback", "See an instructor's student-feedback summary"),
    # Audit > Forms.
    #
    # `audit.form.view` is a *manager* key, not a plain read: it bypasses
    # both the PUBLISHED check and role targeting, so a holder sees and
    # can preview drafts aimed at other roles. Everyone else reaches a
    # form through `_can_access_form` — published + targets a role they
    # hold — which needs no key. The label says so rather than the key
    # being renamed, which would cost a migration for no behaviour gain.
    #
    # Publishing pushes a form to a whole role's worth of staff, so it
    # is split from editing its questions.
    ("audit", "audit.form.view", "See every form, including drafts and ones not targeting me"),
    ("audit", "audit.form.add", "Create an audit form"),
    ("audit", "audit.form.edit", "Edit an audit form's questions and target roles"),
    ("audit", "audit.form.publish", "Publish or close an audit form"),
    ("audit", "audit.form.delete", "Delete an audit form (only while it has no responses)"),
    ("audit", "audit.submission.view_all", "See every user's form submissions"),

    # Module 9 — Tasks
    #
    # Tasks are self-service: anyone can create one and assign it, see
    # the ones they created or were assigned, edit their own fields and
    # complete what is assigned to them — all without a permission.
    #
    # `tasks.view_all` was already checked in `apps.tasks.views._scope_for`
    # but was missing from this catalogue entirely, so it could never be
    # granted and the Tasks Report was superuser-only in practice.
    ("tasks", "tasks.view_all", "See every user's tasks (Tasks Report)"),
    ("tasks", "tasks.delete_any", "Delete anyone's task"),

    # Module 1 — Dashboard
    #
    # One key per card on the dashboard home page, so each tile can be
    # switched on independently. These are presentation gates: the
    # underlying endpoints still enforce their own data permissions, so
    # granting a card without the matching feature perm shows an empty
    # tile rather than leaking anything.
    ("dashboard", "dashboard.sessions.view", "See my sessions for today"),
    ("dashboard", "dashboard.sessions.view_all", "See everyone's sessions for today"),
    # `dashboard.sessions_count.view` (the Today's Sessions count tile)
    # was dropped with the tile on 2026-11-27; the sessions table shows
    # the count in its heading.
    ("dashboard", "dashboard.leads.view", "See lead stats and the priority review list"),
    # Own-data counterpart to the tile above: counts only leads whose
    # `assign_to` is the caller, so a counsellor can be given their own
    # figure without the institute-wide one.
    ("dashboard", "dashboard.my_leads.view", "See the count of active leads assigned to me"),
    ("dashboard", "dashboard.enrollments.view", "See the active enrolments count"),
    ("dashboard", "dashboard.students.view", "See the total students count"),
    ("dashboard", "dashboard.my_work.view", "See my reports and plans feed"),
    # Campus cards (ported from the PHP dashboard) + the batch-wise
    # breakdown behind each card. Unlike the tiles above this one is NOT
    # purely presentational: it backs its own endpoints, so the card key
    # is a real read permission and the scope key widens it from the
    # user's own campuses to every campus (same split as
    # `academics.batch_report.view` / `.view_all_campuses`).
    ("dashboard", "dashboard.campuses.view", "See the campus cards and their batch-wise student counts"),
    ("dashboard", "dashboard.campuses.view_all_campuses", "See campus cards for every campus, not just mine"),
    ("dashboard", "dashboard.daily_report.submit", "Fill in my daily report"),
    ("dashboard", "dashboard.admin_daily.submit", "Fill in my admin daily report"),

    # Module HR — Relieving (exit workflow + experience letter). Deciding
    # a level needs no key: only the snapshotted L1–L4 approver can, and
    # there is no override / direct-accept shortcut (user rule
    # 2026-11-06: strict four-manager approval).
    ("hr", "hr.relieving.submit_for_others", "Submit relieving on behalf of others"),
    ("hr", "hr.relieving.view_all", "View all relieving applications (Relieving Dashboard)"),
    ("hr", "hr.relieving.report", "Open the Relieving Report (all applications, CSV)"),
    ("hr", "hr.relieving.finalize", "Send the experience letter; finalize a legacy APPROVED application"),
    ("hr", "hr.relieving.managers", "Manage the Relieving Managers master (L1–L4 per institute)"),
    # Module HR — Holiday Calendar. Viewing is open to every employee
    # (own campus), so there is no `.view` key.
    ("hr", "hr.holiday.add", "Add a holiday to the calendar"),
    ("hr", "hr.holiday.edit", "Edit a holiday"),
    ("hr", "hr.holiday.delete", "Delete a holiday"),

    # Student & Parent Portal
    ("courseware", "courseware.view", "See courseware topics"),
    ("courseware", "courseware.add", "Publish a courseware topic"),
    ("courseware", "courseware.edit", "Edit a courseware topic and its attachments"),
    ("courseware", "courseware.delete", "Delete a courseware topic or attachment"),
    # Module 6.7 — Academics > Student Leaves
    #
    # The mentor console is self-service and deliberately needs no key:
    # a batch mentor is identified by `batch_mentor_email`, and the
    # queue is empty for anyone who mentors nothing. The keys below
    # widen that (view_all) or authorise an action on it.
    #
    # Approving and rejecting are separate, and both are scoped to the
    # batches you mentor unless you also hold `view_all`.
    ("student_leaves", "student_leaves.view_all", "See every student leave, not just my batches"),
    ("student_leaves", "student_leaves.approve", "Approve a student leave"),
    ("student_leaves", "student_leaves.reject", "Reject a student leave"),
    ("student_leaves", "student_leaves.report.view", "See the student leave report for my campuses"),
    ("student_leaves", "student_leaves.report.view_all", "See the student leave report for every campus"),
    ("student_leaves", "student_leaves.delete", "Delete a student leave application"),
    # Module 6.8 — Academics > Document Requests
    #
    # Students request institute-issued documents (TC, Bonafide, Study
    # Certificate, Bank Letter, LOR) from the portal; staff decide and
    # attach the issued file. Approving and rejecting are separate, and
    # the list is campus-scoped unless `view_all` is held.
    ("student_documents", "student_documents.view", "See document requests for my campuses"),
    ("student_documents", "student_documents.view_all", "See document requests from every campus"),
    ("student_documents", "student_documents.approve", "Approve a document request and attach the issued file"),
    ("student_documents", "student_documents.reject", "Reject a document request"),
    # Module 6.9 — Academics > Appointments
    #
    # Students book a meeting with a team or a named faculty member.
    # A faculty member reaching their OWN queue is self-service and
    # needs no key — the list is empty for anyone nothing is addressed
    # to. `view_all` widens that to every colleague's requests.
    #
    # Confirming, declining and completing are separate: the first two
    # authorise the meeting, the third records that it happened.
    ("appointments", "appointments.view_all", "See every student appointment request"),
    ("appointments", "appointments.confirm", "Confirm an appointment and set the date, time and venue"),
    ("appointments", "appointments.decline", "Decline an appointment request"),
    ("appointments", "appointments.complete", "Mark an appointment as completed"),
    ("admissions", "admissions.parent.view", "See a student's parent account"),
    ("admissions", "admissions.parent.add", "Create a parent account for a student"),
    # Module 12 — Communication > Bulk Email
    #
    # `send` implies seeing your own History; `manage` widens that to
    # every campaign and unlocks pause / resume / cancel / retry on
    # anyone's. Templates and the suppression list are readable by any
    # bulk-email user (Compose needs them) and editable with `manage`.
    ("comms", "comms.bulk_email.view", "See my bulk email campaigns and their delivery history"),
    ("comms", "comms.bulk_email.send", "Compose and send a bulk email"),
    ("comms", "comms.bulk_email.manage", "See everyone's bulk email campaigns; pause, cancel or retry any"),
    ("comms", "comms.template.view", "See saved email templates"),
    ("comms", "comms.template.manage", "Create, edit and delete email templates"),
    ("comms", "comms.suppression.view", "See the unsubscribe / suppression list"),
    ("comms", "comms.suppression.manage", "Add to and remove from the suppression list"),
    # System Emails — the wording of every mail the ERP sends (receipts,
    # links, leave, relieving, credentials…). `view` opens the page and
    # previews; `manage` edits subject/body/Reply-To/CC, attachments,
    # the institute header/footer layout, reverts and test-sends.
    ("comms", "comms.system_email.view", "See the system email templates and preview them"),
    ("comms", "comms.system_email.manage", "Edit system email templates, attachments and the email layout"),
]


# Keys that TAKE access away when held. "Everything" roles (Admin) must
# never receive them, or the role would be narrower than a plain one.
RESTRICTIVE_KEYS = frozenset({
    "master.campus.view_own_only",
})


def seed_permissions():
    keys = set()
    for module, key, label in CATALOGUE:
        Permission.objects.update_or_create(
            key=key,
            defaults={"module": module, "label": label},
        )
        keys.add(key)
    # Prune permissions dropped from the catalogue so re-seeding fully
    # reconciles the DB (e.g. retired faculty_daily scopes). The catalogue
    # is the single source of truth — admins never mint their own keys.
    stale = Permission.objects.exclude(key__in=keys)
    removed = stale.count()
    stale.delete()
    return removed


def seed_admin_role():
    role, _ = Role.objects.get_or_create(
        name="Admin",
        defaults={
            "description": "Full access — assign sparingly.",
            "is_system": True,
        },
    )
    role.is_system = True
    role.save(update_fields=["is_system"])
    role.permissions.set(
        Permission.objects.exclude(key__in=RESTRICTIVE_KEYS)
    )
    return role


# Permission keys auto-granted to a new employee.
#
# The frontend sidebar gates each menu group on its module key being
# present in the user's `modules` list, which is derived from their
# permissions. So we grant the minimum set of perms whose presence
# unlocks the right sidebar groups for an everyday employee:
#
#   audit.course_end.submit → "Audit" group (so they can submit own
#                              Faculty Daily / Course-End / Self-Appraisal)
#
# All listed perms also gate at least one endpoint that the employee
# legitimately needs. Anything more sensitive (view_all, approve_any,
# manage) stays admin-only and is granted later from the Users page.
#
# NOT `leaves.report.view`: that key opens the campus-wide leave report.
# The self-service Leaves menu (Apply, My Leaves, Balances) is shown to
# every user with an employee profile instead — see Sidebar.tsx.
FACULTY_PERMISSION_KEYS = [
    "audit.course_end.submit",
    # Fill their own daily report (Dashboard → Daily Report).
    "dashboard.daily_report.submit",
    # Baseline dashboard tiles: own sessions + own reports feed. Every
    # other tile (leads / enrolments / students / engagement) is granted
    # explicitly from the Roles page.
    "dashboard.sessions.view",
    "dashboard.my_work.view",
]


def seed_faculty_role():
    """Baseline role assigned to every freshly-provisioned employee.

    The keys in `FACULTY_PERMISSION_KEYS` are intentionally minimal —
    HR grants extra access from the Users page when needed.
    """
    role, _ = Role.objects.get_or_create(
        name="Faculty",
        defaults={
            "description": (
                "Baseline access for employees: self-service leaves, "
                "personal timetable / attendance / tests / certificates, "
                "own daily reports, and tasks."
            ),
            "is_system": True,
        },
    )
    role.is_system = True
    role.description = role.description or (
        "Baseline access for employees: self-service leaves, "
        "personal timetable / attendance / tests / certificates, "
        "own daily reports, and tasks."
    )
    role.save(update_fields=["is_system", "description"])
    perms = Permission.objects.filter(key__in=FACULTY_PERMISSION_KEYS)
    role.permissions.set(perms)
    return role


# Permanent roles besides Admin: they can't be deleted or renamed. Other
# code finds them by name (e.g. the timetable faculty picker filters on
# Faculty / HOD), so a rename would silently break it.
SYSTEM_ROLES = {
    "Faculty": "Baseline access for employees.",
    "HOD": "Head of department.",
    "HR": "Human resources.",
}


def seed_system_roles():
    """Ensure every `SYSTEM_ROLES` entry exists and is flagged system.

    Never touches permissions — those are managed from the Roles page
    (unlike `seed_faculty_role`, which resets Faculty's grants)."""
    for name, description in SYSTEM_ROLES.items():
        role = Role.objects.filter(name__iexact=name).first()
        if role is None:
            Role.objects.create(name=name, description=description,
                                is_system=True)
        elif not role.is_system:
            role.is_system = True
            role.save(update_fields=["is_system"])


def seed_all():
    seed_permissions()
    seed_admin_role()
    seed_faculty_role()
    seed_system_roles()
