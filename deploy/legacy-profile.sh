#!/bin/bash
# =============================================================================
# JD ERP - profile of the legacy copy (runs on the NEW VPS, as root)
# READ-ONLY: only SELECTs on dkul_legacy (the copy on this VPS). The legacy
# server is not contacted and jd_erp_db is not touched.
#
# Output /home/mahir/legacy_profile.txt holds ONLY
#   * counts per status code, counts of duplicates / broken links / bad dates
#   * master lists (campuses, programs, batches, subjects, fee templates ...)
# No student, parent, lead or staff names, phones, emails or passwords.
#
#   bash /home/mahir/deploy/legacy-profile.sh
# =============================================================================
set -uo pipefail
[[ $EUID -eq 0 || ${PROFILE_TEST:-} == yes ]] || { echo "run as root"; exit 1; }
DB="${LEGACY_DB:-dkul_legacy}"; OUT="${OUT:-/home/mahir/legacy_profile.txt}"; MYSQL="${MYSQL:-mysql}"
umask 077; TMP=$(mktemp); trap 'rm -f "$TMP"' EXIT; FAILED=0
q() { echo; echo "## $1"; $MYSQL -B "$DB" -e "SET SESSION sql_mode=''; SET SESSION TRANSACTION READ ONLY; $2" 2>&1 || { echo "!! QUERY FAILED"; FAILED=$((FAILED+1)); }; }
codes() { q "codes $1.$2" "SELECT \`$2\` AS value, COUNT(*) AS n FROM \`$1\` GROUP BY \`$2\` ORDER BY n DESC LIMIT 60"; }
# ids stored as text are cast, so the index on the numeric id is used (emp_id is really text)
orphan() { local k="CAST(a.\`$2\` AS SIGNED)"; [[ $4 == emp_id ]] && k="a.\`$2\`"
  q "orphans $1.$2 -> $3.$4" "SELECT COUNT(*) AS n FROM \`$1\` a LEFT JOIN \`$3\` b ON b.\`$4\`=$k WHERE b.\`$4\` IS NULL"; }
dups() { q "duplicates $1 ($2)" "SELECT COUNT(*) AS groups_dup, COALESCE(SUM(c),0) AS rows_in_them FROM (SELECT COUNT(*) c FROM \`$1\` GROUP BY $2 HAVING c>1) x"; }

{
echo "legacy profile $(date '+%F %T')"
for x in student_master.status student_master.active_status student_master.acad_year student_master.gender \
  student_master.category student_master.study_medium student_master.Nationality student_master.blood_group \
  student_enrollmentdata.enrollment_status student_enrollmentdata.acad_year student_enrollmentdata.addfee \
  student_sem_map.status student_installment.installment_type student_installment.installment_status \
  feecollection.receipt_status feecollection.Payment_mode feecollection_penalty.receipt_status \
  feecollection_penalty.Payment_mode appln_feecollection.receipt_status appln_feecollection.Payment_mode \
  student_concession.c_status attendance_master.attendance timetable_pub.att_type timetable_pub.att_status \
  timetable_pub.freeze_status marksentry.publish assignment_master.assmentype assignment_studentmarks.status \
  assignment_student_status.status test_questions.qns_type stud_test_status.status test_mapping.status \
  emp_master.status emp_master.employment_type emp_master.entity emp_master.campus emp_relieving.status \
  emp_relieving.rltype emp_leaves_apply.leave_status emp_leaves_apply.leave_type emp_compoff_apply.compoff_status \
  student_leaves.status student_requests.status student_requests.request_id task_master.status \
  leads.lead_status_id leads.source leads.campus leads.course leads.acad_year lead_followup.lead_feedback \
  mentoring_master.mentoring_type users.status users.role_id subject_master.iselective subject_master.type \
  extradata.header_id pg_extardata.header_id faculty_daily_report.fdid holiday_calender_master.holiday_type; do
  codes "${x%%.*}" "${x#*.}"
done

for t in academic_years institute_master degree_master sem_master sem_mapping lead_source lead_status \
  lead_feedback_master leave_types role_master dept_master designation_master header_master request_master \
  student_category attendance_type attendance_classtype faculty_daily_report_master timetable_slots; do
  q "master $t" "SELECT * FROM \`$t\`"
done
q "master campus_master"    "SELECT campus_id, campus_name, campus_shname, degree_id FROM campus_master"
q "master program_master"   "SELECT * FROM program_master"
q "master course_master"    "SELECT course_id, course_name, program_id, sem_id FROM course_master"
q "master classroom_master" "SELECT * FROM classroom_master"
q "master batch_master"     "SELECT b.batch_id, b.batch_name, b.batch_shname, b.program_id, b.campus_id, b.acad_year, COUNT(e.enrollment_id) AS enrollments FROM batch_master b LEFT JOIN student_enrollmentdata e ON e.batch_id=b.batch_id GROUP BY b.batch_id, b.batch_name, b.batch_shname, b.program_id, b.campus_id, b.acad_year"
q "master subject_master"   "SELECT subject_id, subject_name, subject_code, credits, campus_id, program_id, sem_id, iselective, type FROM subject_master"
q "master fee_master"       "SELECT fee_id, fee_template_name, acad_year, program_id, course_id, campus_id, application_fee, course_fee, Total_fee FROM fee_master"

dups student_master application_form_id
dups student_master s_mail
dups student_master inst_mail
dups student_enrollmentdata "student_id, sem_id, acad_year, batch_id"
dups feecollection receipt_no
dups feecollection_penalty receipt_no
dups appln_feecollection receipt_no
q "receipt numbers shared across the three receipt tables" "SELECT COUNT(*) AS n FROM (SELECT receipt_no FROM (SELECT DISTINCT receipt_no, 1 t FROM feecollection UNION ALL SELECT DISTINCT receipt_no, 2 FROM feecollection_penalty UNION ALL SELECT DISTINCT receipt_no, 3 FROM appln_feecollection) u GROUP BY receipt_no HAVING COUNT(*)>1) v"
dups student_installment "enrollment_id, installment_type"
dups marksentry "studentid, subjectid, semid"
dups attendance_master "student_id, tt_pub_slotid"
dups assignment_studentmarks "assignment_id, student_id"
dups test_mapping "test_id, student_id"
dups timetable_pub "batch_id, attendance_date, slot_id"
dups timetable_pub "instur_id, attendance_date, slot_id"
dups subject_master subject_code
dups batch_master "batch_name, program_id, campus_id, acad_year"
dups faculty_daily_report "faculty_id, rep_date, fdid"
dups emp_master emp_id
dups emp_master emp_email1
dups holiday_calender_master "campus_id, holiday_date"
dups users user_name

orphan student_enrollmentdata student_id student_master pk_id
orphan student_enrollmentdata batch_id batch_master batch_id
orphan student_enrollmentdata fee_id fee_master fee_id
orphan student_enrollmentdata sem_id sem_master sem_id
orphan feecollection enroll_id student_enrollmentdata enrollment_id
orphan feecollection installment_id student_installment installment_id
orphan feecollection_penalty enroll_id student_enrollmentdata enrollment_id
orphan appln_feecollection student_id student_master pk_id
orphan appln_feecollection student_id student_enrollmentdata student_id
orphan student_installment enrollment_id student_enrollmentdata enrollment_id
orphan student_concession enroll_id student_enrollmentdata enrollment_id
orphan attendance_master tt_pub_slotid timetable_pub pk_id
orphan attendance_master student_id student_master pk_id
orphan attendance_master student_id student_enrollmentdata enrollment_id
orphan timetable_pub instur_id users user_id
orphan timetable_pub instur_id emp_master pk_id
orphan timetable_pub sub_id subject_master subject_id
orphan timetable_pub slot_id timetable_slots slot_id
orphan marksentry studentid student_master pk_id
orphan marksentry studentid student_enrollmentdata enrollment_id
orphan marksentry subjectid subject_master subject_id
orphan assignment_studentmarks student_id student_master pk_id
orphan assignment_studentmarks assignment_id assignment_master assignment_id
orphan courseware_attachment ctopic_id courseware_master ctopic_id
orphan batch_master batch_mentor users user_id
orphan batch_master batch_mentor emp_master pk_id
orphan faculty_daily_report faculty_id users user_id
orphan faculty_daily_report faculty_id emp_master pk_id
orphan users emp_pkid emp_master pk_id
orphan emp_leaves_apply emp_id emp_master emp_id
orphan emp_leaves_apply emp_id emp_master pk_id
orphan lead_followup lead_id leads pkid
orphan lead_followup lead_id lead_master lead_id

q "students without any enrolment" "SELECT s.status, s.active_status, COUNT(*) AS n FROM student_master s LEFT JOIN student_enrollmentdata e ON e.student_id=s.pk_id WHERE e.enrollment_id IS NULL GROUP BY s.status, s.active_status"
q "students by active_status x enrollment_status" "SELECT s.active_status, e.enrollment_status, COUNT(*) AS enrolments, COUNT(DISTINCT s.pk_id) AS students FROM student_master s JOIN student_enrollmentdata e ON e.student_id=s.pk_id GROUP BY s.active_status, e.enrollment_status"
q "students with more than one active enrolment" "SELECT COUNT(*) AS n FROM (SELECT student_id FROM student_enrollmentdata WHERE enrollment_status=1 GROUP BY student_id HAVING COUNT(*)>1) x"
q "missing required student fields" "SELECT SUM(COALESCE(student_name,'')='') no_name, SUM(dob IS NULL OR YEAR(dob)=0) no_dob, SUM(COALESCE(gender,'')='') no_gender, SUM(COALESCE(s_mobile,'')='') no_mobile, SUM(COALESCE(s_mail,'')='') no_mail, SUM(COALESCE(inst_mail,'')='') no_inst_mail, SUM(COALESCE(s_password,'')='') no_portal_pw, SUM(COALESCE(program_id,0)=0) no_program, SUM(COALESCE(campus_id,0)=0) no_campus FROM student_master"
q "receipt date shapes"     "SELECT REGEXP_REPLACE(receipt_date,'[0-9]','9') AS shape, COUNT(*) AS n FROM feecollection GROUP BY shape ORDER BY n DESC LIMIT 20"
q "installment date shapes" "SELECT REGEXP_REPLACE(installment_date,'[0-9]','9') AS shape, COUNT(*) AS n FROM student_installment GROUP BY shape ORDER BY n DESC LIMIT 20"
q "receipt number shapes"   "SELECT campus_id, REGEXP_REPLACE(receipt_no,'[0-9]+','9') AS shape, MIN(receipt_slno) lo, MAX(receipt_slno) hi, COUNT(*) AS n FROM feecollection GROUP BY campus_id, shape ORDER BY n DESC LIMIT 60"
q "fee receipts per year (control totals)"         "SELECT YEAR(entry_date) y, receipt_status, COUNT(*) n, SUM(receipt_amount) total, SUM(basic_fee) basic, SUM(CGST) cgst, SUM(SGST) sgst, SUM(IGST) igst FROM feecollection GROUP BY y, receipt_status"
q "penalty receipts per year (control totals)"     "SELECT YEAR(entry_date) y, receipt_status, COUNT(*) n, SUM(receipt_amount) total FROM feecollection_penalty GROUP BY y, receipt_status"
q "application receipts per year (control totals)" "SELECT YEAR(entry_date) y, receipt_status, COUNT(*) n, SUM(receipt_amount) total FROM appln_feecollection GROUP BY y, receipt_status"
q "installment totals"      "SELECT installment_type, COUNT(*) n, SUM(CAST(installment_amount AS DECIMAL(14,2))) total FROM student_installment GROUP BY installment_type"
q "concession totals"       "SELECT c_status, COUNT(*) n, SUM(concession_amount) total FROM student_concession GROUP BY c_status"
q "attendance per year"     "SELECT YEAR(p.attendance_date) y, a.attendance, COUNT(*) n FROM attendance_master a JOIN timetable_pub p ON p.pk_id=CAST(a.tt_pub_slotid AS SIGNED) GROUP BY y, a.attendance"
q "elective_subjects shapes" "SELECT REGEXP_REPLACE(elective_subjects,'[0-9]+','9') AS shape, COUNT(*) n FROM student_enrollmentdata GROUP BY shape ORDER BY n DESC LIMIT 20"
q "lead phone lengths"      "SELECT CHAR_LENGTH(phone) len, COUNT(*) n FROM leads GROUP BY len ORDER BY n DESC LIMIT 20"
q "rows per table"          "SELECT 'lead_master' t, COUNT(*) n FROM lead_master UNION ALL SELECT 'leads', COUNT(*) FROM leads UNION ALL SELECT 'lead_activity', COUNT(*) FROM lead_activity UNION ALL SELECT 'lead_followup', COUNT(*) FROM lead_followup UNION ALL SELECT 'mentoring_master', COUNT(*) FROM mentoring_master UNION ALL SELECT 'ps_master', COUNT(*) FROM ps_master UNION ALL SELECT 'ps_emp_monthly', COUNT(*) FROM ps_emp_monthly UNION ALL SELECT 'old_data_dump', COUNT(*) FROM old_data_dump UNION ALL SELECT 'awards_portfolio', COUNT(*) FROM awards_portfolio UNION ALL SELECT 'admin_daily_report', COUNT(*) FROM admin_daily_report UNION ALL SELECT 'topic_master', COUNT(*) FROM topic_master"
} > "$TMP"
if [[ $EUID -eq 0 ]]; then install -o mahir -g mahir -m 600 "$TMP" "$OUT"; else cp "$TMP" "$OUT"; fi
echo "DONE  $(grep -c '^## ' "$OUT") sections, failed queries: $(grep -c '^!! QUERY FAILED' "$OUT")  -> $OUT"
