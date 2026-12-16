# Legacy import mapping: old PHP tables → new ERP

Draft 2, 2026-12-15. Basis: structure of `dkul_legacy` (103 tables, 7 views), the legacy PHP source, and the models in `apps/`.
Section 7 holds what the data profile showed (`legacy-profile.sh`, run 2026-12-15). It settles the points marked **[P]** and wins where an earlier section differs. The client accepted all recommendations in section 5 on 2026-12-15.

## 1. Rules

- The importer reads `dkul_legacy` and `/var/www/jd-erp-legacy/uploads`, and writes only to the new ERP.
- Institutes, campuses, programs, program years, semesters, roles and the 131 employees come first from the old Django server (command sheet 6b). Legacy rows are **matched** to them and never create duplicates.
- Every import starts on an empty database. A table `legacy id → new id` is kept so that each record can be traced and each module re-run.
- A row that cannot be imported goes to a rejects CSV with the reason. Nothing is dropped silently.
- No email, SMS, WhatsApp or bell notification is sent during import. Installments overdue at cutover are marked as already reminded.
- Zero dates (`0000-00-00`) become empty, or use the fallback listed below.

## 2. Code translations (read from the PHP source)

| Legacy field | Legacy value → new value |
|---|---|
| `student_enrollmentdata.enrollment_status` | 1 → Active, 2 → Promoted, 5 → Alumni. Other values **[P]** |
| `student_master.active_status` | 0 → active. Anything else → latest enrolment Dropped, portal login off **[P]** |
| `student_master.category` | 1 SC, 2 ST, 3 OBC, 4 GM → General, 5 → Other |
| `receipt_status` | 1 → Active, 2 → Cancelled (`remarks` = reason) |
| `Payment_mode` | 0 Cash, 1 Cheque, 2 Online, 3 Debit card → Online, 4 Credit card → Online (card type kept in notes) |
| `installment_type` | 0 Down payment, 1–5 = 1st–5th installment |
| `student_concession.c_status` | 0 → Pending, 1 → Approved |
| `attendance_master.attendance` | P → Present, A → Absent, L → Late, H → Holiday (no equivalent, see Q3) |
| `leave_status`, `compoff_status` | 1 Pending, 2 Approved, 3 Rejected |
| `test_questions.qns_type` | 1 → MCQ, 2 → Short answer |
| `task_master.status` | 1 → Completed, otherwise Pending |

## 3. Modules, in import order

| # | Legacy | New | Notes |
|---|---|---|---|
| 1 | `academic_years`, `institute_`, `campus_`, `program_`, `course_`, `sem_`, `degree_`, `dept_`, `designation_master` | Same masters | Match by code or name; I prepare a match list from the profile. Unmatched rows are created only after you approve the list |
| 2 | `emp_master`, `users`, `user_campus`, `emp_reporting_managers` | Employee, User | Match by employee code, then email. The ~169 legacy staff beyond the 131 are needed as history owners: created Inactive, no login |
| 3 | `classroom_`, `batch_`, `subject_master`, `timetable_slots`, `fee_master`, `instur_program_sem_sub`, `holiday_calender_master` | Classroom, Batch, Subject, TimeSlot, FeeTemplate, CurriculumMapping, Holiday | New subject codes must be unique across all programs. Repeated legacy codes get a suffix **[P]** |
| 4 | `student_master`, `extradata`, `pg_`, `ug_`, `dip_extardata`, `student_remarks` | Student, StudentDocument, StudentRemark, portal login | Photo = `student_images/<id>.jpg`. Login = institute email |
| 5 | `student_enrollmentdata`, `student_sem_map` | Enrollment | One row per semester, the same in both systems |
| 6 | `student_installment`, `student_concession`, `feecollection`, `feecollection_penalty`, `appln_feecollection` | Installment, Concession, FeeReceipt, OtherFee | Original receipt numbers are kept. Penalty → OtherFee "Late payment". Application fee → see Q2 |
| 7 | `timetable_pub`, `attendance_master` (683k) | ScheduleSlot, Attendance | The new ERP forbids two classes for one batch or one teacher in the same slot. Legacy clashes **[P]** |
| 8 | `marksentry` | MarksEntry | One row per student + subject + semester. Legacy enters IA and EA separately, so rows are merged **[P]** |
| 9 | `assignment_*`, `courseware_*`, `test_*`, `stud_test_status`, `student_test_response` | Assignment, Courseware, Test | 27 GB + 12 GB of files, all kept (client decision 2026-12-05) |
| 10 | `leads`, `lead_followup`, `lead_activity` | Lead, LeadFollowup, LeadUtm | The campus and course are free text in `leads` and need a value map **[P]** |
| 11 | `emp_leaves_apply`, `emp_compoff_apply`, `emp_leave_master`, `emp_relieving` | Leaves, RelievingApplication | Leave types matched by short name |
| 12 | `faculty_daily_report` (76k), `admin_daily_report`, `task_master`, `student_leaves`, `student_requests`, `awards_portfolio` | Daily reports, Task, StudentLeaveApplication, DocumentRequest, ClosingAward | Daily report rows are merged into one per teacher per day |

## 4. Proposed: not imported

These stay readable in `dkul_legacy` on the VPS until sign-off.

| Legacy | Why |
|---|---|
| `menu_master`, `page_master`, `page_role_master`, `role_master` | Replaced by the new permission system |
| `logs`, `student_logs`, `user_logs`, `qrcode_logs`, `emai_via_sparkpost`, `whatsapp_*`, `urls`, `report_links` | Technical logs and old links |
| `copy_leads` | Looks like a leftover copy |
| `timetable_schedule`, `timetable_slotmapping`, `timeslot_mapping`, `timetable_day` | Weekly templates; the dated timetable (`timetable_pub`) is imported |
| `ps_*` (payroll) | The new ERP has no payroll module yet |
| `mentoring_master`, `topic_master` | The new ERP has no matching screen |
| `old_data_dump` | Older results in spreadsheet form. See Q4 |
| `lead_master` | Probably an earlier lead table; confirmed by the profile **[P]** |

## 5. Questions for the client

| # | Question | Recommendation |
|---|---|---|
| Q1 | Should students keep their current portal password? | Yes, so nobody needs a new login at cutover |
| Q2 | Application fee receipts (about 1,900) have no separate place in the new ERP. May they appear as "Application fee" under the student's first enrolment? | Yes. Students who never enrolled are listed separately for a decision |
| Q3 | Attendance marked "Holiday": leave it out? | Yes. The class is shown as cancelled and does not count in the percentage |
| Q4 | Is `old_data_dump` (older marks and attendance) still needed in the ERP? | No. Keep it as an archive export |
| Q5 | Payroll and mentoring history have no module in the new ERP. Is an archive export enough? | Yes |
| Q6 | Import all leads (about 43,000) or only recent years? | All, so that repeat enquiries are recognised |

## 6. Checks before sign-off (`legacy_reconcile`)

Legacy and new must agree, or each difference must be listed and signed off:
- students per status, enrolments per academic year and status
- receipts: count and total rupees per year and status, plus GST totals
- installment and concession totals
- attendance rows per year and status, marks rows, leads per status
- every file referenced by an imported record exists and has the same size

## 7. Findings from the data profile (2026-12-15)

Sizes: 4,664 students, 10,544 enrolments, 11,269 fee receipts, 2,598 application receipts, 1,015,649 attendance rows, 72,150 timetable classes, 52,689 leads, 341 staff.

### Settled
| Point | Result |
|---|---|
| Enrolment status | 1, 2, 5 as in section 2. One row with 0 → rejects |
| `active_status` | 0 Active, 1 Inactive (286 students), 3 Dropout (254). Inactive also loses the portal login |
| Lead status | 1 or empty → Active, 2 → Inactive, 3 and 5 (form submitted / link sent) → Application Submitted and Interested, 4 → Enrolled |
| Receipt numbers | No duplicates, also not across the fee and application tables. Kept as they are |
| Penalty receipts, mentoring, payroll, topics, student requests, comp-off applications | Empty in the legacy ERP. Nothing to import |
| `lead_master` | 46 rows, old table. Not imported |
| Marks | 1,944 rows, no duplicates, no merging needed |
| Installment types | 52 enrolments repeat a type, so installments are numbered by due date |
| Subject codes | 268 codes are shared by 1,305 subjects. Suffix = legacy subject id |
| `attendance_master.student_id` | Is the student id, not the enrolment id |
| `faculty_id`, `instur_id`, `batch_mentor` | Are `users.user_id`, not the employee id |
| `emp_leaves_apply.emp_id` | Is `emp_master.pk_id` |
| Daily report type 3 (Seminar) | Goes under "Others" |

### Needs code in the new ERP
10,467 teacher + date + slot combinations (22,995 classes) have one teacher in several batches at once, and 476 have a batch with two classes. The new ERP blocks both for "Scheduled" classes, and its attendance reports count only "Scheduled" classes, so importing them as "Completed" would hide their attendance. Solution: mark imported classes and exempt only those from the two rules.

### Broken links in the legacy data (go to the rejects list)
44 fee receipts and 49 installments without an enrolment, 10 application receipts without a student, 120 + 291 attendance rows, 1,890 classes with a deleted subject, 509 with a deleted teacher, 148 lead follow-ups, 85 + 122 assignment submissions, 1 enrolment without a student.

### Control totals for `legacy_reconcile`
| Receipts | Count | Amount (Rs) |
|---|---|---|
| Fee receipts, active | 11,222 | 594,123,717 |
| Fee receipts, cancelled | 47 | 1,817,060 |
| Application receipts | 2,598 | 3,850,000 |
| Concessions, all never approved | 189 | 6,090,120 |

Figures are from the 2026-12-14 copy. The copy is refreshed before every import, so the totals are recalculated each time.

Program list: `legacy_program_match.csv`.

## 8. Decisions of 2026-12-15 (second round)

| Point | Decision |
|---|---|
| Campuses | For now only the 7 legacy campuses and their data are shown: Bengaluru, Goa, Hyderabad, Cochin, Vijayawada, Mumbai, Tiruppur. One Cochin campus; further campuses are added later |
| Programs | All 11 `CONFIRM` rows are the same program: match them |
| Concessions | The 189 unapproved ones are imported as Pending |
| Pending leaves (staff and student) | Only those with future dates are imported. The rest stay in the archive. Approved and rejected leaves are imported as history |

"Archive" = the data stays in `dkul_legacy` on the VPS and is not visible in the ERP.

## 9. Legacy Archive page and clean-up of `dkul_legacy` (decided 2026-12-15)

- **Admin → Legacy Archive** gives one CSV per archived module (key `accounts.legacy_archive`, code `apps/common/legacy_archive.py`).
- `dkul_legacy` is never deleted. After sign-off only, a separate script removes the rows that were imported. Until then the full copy is needed: every rehearsal reads it, and `legacy_reconcile` compares against it.
- The script works from the `legacy id -> new id` table, so a row goes only if it really was imported. Archived **and rejected** rows stay.
- `users`, `emp_master` and `student_master` are trimmed to id and name (no passwords), because the archive downloads take names from them. Small lists (batches, subjects, slots, classrooms, leave types, roles) stay.
- At cutover, set `LEGACY_CUTOVER_DATE=YYYY-MM-DD` in `.env`. Pending leaves dated before it are archived, later ones imported.

## 10. How stage 1 is built (`apps/legacy`, 2026-12-15)

| Topic | Rule |
|---|---|
| Amount due | Imported enrolments are charged the sum of **their own installments** (`Enrollment.fee_from_schedule`). A fee plan is never applied to them: about 6,000 old enrolments have no plan and would otherwise be charged a full current fee. `legacy_reconcile` writes a CSV of every enrolment where the plan and the installments differ, or where there are no installments |
| Fee plans | Imported **inactive**, for reference. Plans for new admissions must be active and include the registration fee |
| Student logins | Only students who are active and have an active enrolment, with their current password. Login name = institute e-mail. An e-mail shared by several students stays with the current / most recent one; the others are listed |
| Parent logins | Old: the student's e-mail plus a second password. New: the father's or mother's own e-mail with the same password, if that e-mail is not used elsewhere. Others are listed. Siblings cannot share one login |
| Alumni page | The old ERP only had enrolment status 5. Step `alumni` (after the marks) creates one `AlumniRecord` per Alumni student from the newest Alumni enrolment: year = end of its academic year, final % = published marks. E-mail, phone, job and status are filled once and never overwritten; a student moved to Alumni in the new ERP keeps that record. `legacy_reconcile` checks the count |
| Dropout, Inactive | Last live or promoted enrolment → Dropped, with the old remark. Alumni stay alumni |
| Application receipts | Paid "Application fee" under the first enrolment. Never enrolled → rejects |
| Staff not in the new list | Created Inactive, with a login that cannot be used. Anyone still active in the old ERP is listed |
| Missing values | No date of birth → 01-01-2000, no gender → Other, no installment date → entry date. All listed |
| Times | Old times are Indian time and are converted to UTC |

## 11. Repeated import (decided 2026-12-15)

- The old ERP stays in use during testing; changes are brought over by running `legacy_import all` again on a fresh copy. The new database is not emptied.
- `LegacyMap.prints` holds a short hash per field of what the old ERP said last time. Only fields whose hash changed are written.
- Kept in step: batches, subjects, fee plans, students, documents, remarks, enrolments, installments, concessions, receipts, portal passwords, photos. Only added to: years, campuses, programs, program years, staff (the new staff list is the truth).
- A student who becomes Dropout/Inactive loses the portal login, and gets it back when active again.
- Deleted in the old ERP: listed; removed with `--remove-deleted`, never when other records depend on it. Deleted in the new ERP: imported again.

## 12. Stage 2: timetable and attendance (2026-12-15)

- Steps `timetable` and `attendance` of `legacy_import`. Also classrooms, time slots (one per start and end time) and the holiday calendar.
- Imported classes carry `ScheduleSlot.imported` and are exempt from the two clash rules; new classes are not.
- Classes whose subject or teacher login was deleted are left out: the old ERP's own attendance pages skip them too (inner joins on `subject_master` and `users`). 2026-12-15: 2,398 classes, 37,598 attendance rows, mostly deleted subjects.
- A teacher whose login exists but whose staff record was deleted gets an Inactive staff record (341 classes, 1,891 attendance rows); the old ERP counts these.
- Percentages: the old ERP does not count Late as present, the new one does (client decision).
- A class marked Holiday for everybody becomes Cancelled. Holiday marks are not imported. Marked twice: the last one counts.
- Attendance has no `LegacyMap` rows: it is matched by class + student on every run, so the old ERP always wins there.
- `legacy_reconcile` compares present / absent / late and lists what was left out and why.

## 13. Stage 3: marks, assignments, courseware, tests (2026-12-15)

- Step `coursework` (`apps/legacy/importer/coursework.py`); the files follow in step `files`.
- **Assignments**: due date = the latest one any student had (one per assignment here). The whole batch sees it, the old ERP named students one by one. Not given to anybody = not published. Older ones name no batch: the batch most of its students were in is used; if none can be found they are rejected.
- **Submissions**: 1 → Submitted, 2 → Graded, 0 → Resubmit requested. Grading overwrote the submission time in the old ERP, so the time of the uploaded file is used.
- **Marks**: a missing maximum becomes 40. Published stays published.
- **Courseware**: visible to exactly the students it was given to.
- **Tests**: option numbers 1-4 become 0-3. Attempts with an unmarked written answer are Submitted, not Graded.
- **Files**: all types are kept except programs, scripts, web pages, SVG and empty files; those are listed as "File not copied". The step stops before the disk has less than 10 GB left.
- `legacy_reconcile` compares the sum of all IA, EA and assignment points.

Client decisions, 2026-12-15:
- Work of deleted subjects (48 assignments, 196 topics, 810 submissions) is not imported; it stays in `dkul_legacy`, its files in `/var/www/jd-erp-legacy/uploads`. Do not delete that folder.
- Imported courseware the student portal cannot show (Word, PowerPoint, Excel, CAD …) can be downloaded under Admin → Legacy Archive.

## 14. Stage 4: leads (2026-12-15)

Step `leads` (`apps/legacy/importer/leads.py`): `leads`, `lead_followup`, `lead_activity`, `lead_source`. All leads are imported; `lead_master` (46 rows) and `copy_leads` are not.

| Topic | Rule |
|---|---|
| Status | Active or empty → Active, Inactive → Inactive Lead, Application Sent → Interested, Application Submitted and Enrolled → the same |
| Campus | The first campus named in the text. Anything else → Bengaluru, where the old lead list shows it too |
| Course | Same name here or in the old program list, else the website value map, else degree + subject ("Bsc in Jewelry Design" → B.sc in Jewellery Design), preferring programs of that campus. No match → the inactive program "Course not specified (old ERP)" |
| Original text | Course, campus (if not a plain name), date of birth, qualification, "how did you know" and an unusable e-mail address are added to the remarks |
| Chosen once | Campus, program and source are set when a lead is first imported and not touched again, so a correction made here stays |
| Source | Same source here, else created. Unreadable → Other |
| Repeats | Same phone or same e-mail, as for new leads. An e-mail used with more than 5 phone numbers ("na@gmail.com") is ignored |
| Assigned to | The same person, also when the staff member has left. `release_misassigned_leads` would unassign those: do not run it without asking the client |
| Follow-ups | Phone call; old feedback → outcome and disposition. Feedback that says nothing about the student ("Other centre", "Repeated ...") goes to the notes |
| Activity | Goes to the lead's timeline. "Lead Follow-Up updated" is left out, the follow-up itself is there |
| Dates | `leads.created_on` is a timestamp, the rest are not. If staff leads differ from their activity by a fixed number of hours, they are corrected and the report says so |

- No message is sent to a lead by the import.
- `escalate_overdue_hot_leads` is not in the crontab. Keep it so: thousands of old Hot follow-ups are overdue and each would be mailed to the managers.
- Editing a lead whose course is not offered at its campus asks for another course (existing rule of the edit page).
- `legacy_reconcile` compares the number of leads per status.

## 15. Stage 5: leaves, daily reports and the rest (2026-12-15)

Step `records` (`apps/legacy/importer/records.py`). This is the last import stage.

| Old table | Rule |
|---|---|
| `emp_leaves_apply` | Approved and rejected → history. Pending → only with a start date from today (or `LEGACY_CUTOVER_DATE`) on; the rest is in the Legacy Archive. Leave types are matched to the ones here; Visits, Examination duty and Others become "On duty", with the old type at the start of the reason. The old ERP did not store who decided, so "approved by" stays empty |
| `student_leaves` | Same rule for pending ones |
| `emp_relieving` | Status = number of levels that approved; 4 = completed. No letter numbers: the old ERP had none. The employee's status is not changed; anyone relieved there and Active here is listed |
| `task_master` | Same name for the same person twice gets a suffix. Names over 200 characters continue in the description |
| `faculty_daily_report` | One row per teacher and day. Type 3 (Seminar) → Others. Hours were free text: "2:30", "2 hrs", "45 min" are read, anything else stays as text in the description |
| `admin_daily_report` | One row per person and day |
| `awards_portfolio` | Closing report of the batch |
| `instur_program_sem_sub` | Curriculum mapping (which teacher has which subject) |

- If somebody already wrote a daily report in the new ERP for the same day, that one stays and the old one is listed as rejected.
- Comp-off: the old ERP has no record of earned days (`emp_compoff_apply` is empty), so the informational comp-off balance shows minus for staff who took comp-off leave. It blocks nothing.
- Leave allocations (`emp_leave_master`) are empty in the old ERP. HR enters them here; imported leaves inside the allocation period are then counted as taken.
- Empty in the old ERP, nothing to import: comp-off applications, student requests, penalty receipts, mentoring, payroll.
- Not imported: `concession_docs` (2 files; concessions have no file field here), `student_sem_map`.
- `legacy_reconcile` compares report days, report hours and approved leave days.

## 16. What was not brought over (2026-12-15)

`legacy_left_out` (`apps/legacy/left_out.py`) explains every old row with a trial run of the import itself:

| Result | Meaning |
|---|---|
| Imported | The record is here. Every field is compared with what the import would write; differences are counted per field (edited here since) |
| Joined | Rows that became part of another record: several daily report rows of one day |
| Not imported | With the reason: broken in the old ERP (`ctx.reject`) or left out on purpose (`ctx.leave_out`). One CSV per module |
| No reason known | Must not happen. Counted as "TO LOOK AT" |

- Importer code must call `ctx.reject` or `ctx.leave_out` for every row it skips.
- Tables that are not imported are sorted into: Legacy Archive, used for names, not needed, no place here (all rows listed). A table with rows that is in none of these is reported as "NOT COVERED".
- Files: each imported record with an old file is checked for presence and size.
- The CSVs stay when `dkul_legacy` is cleaned up. They were made before it, so do not run the command after the clean-up.
