"""Columns of the old tables the importer reads (for the tests only)."""

TABLES = {
    "academic_years": (
        "pkid:i academic_year acyear_shname status:i"
    ),
    "campus_master": (
        "campus_id:i campus_name campus_shname campus_address camps_phno "
        "campus_mailid campus_img degree_id created_by:i"
    ),
    "program_master": (
        "program_id:i program_name duration program_code inst_id degree_id:i "
        "campus_id"
    ),
    "course_master": (
        "course_id:i course_name program_id:i sem_id created_by:i created_on"
    ),
    "batch_master": (
        "batch_id:i batch_name batch_shname program_id:i campus_id:i acad_year:i "
        "batch_mentor:i created_by:i feedback_link feedback_link_status:i created_on"
    ),
    "subject_master": (
        "subject_id:i subject_name subject_code credits:i campus_id:i program_id:i "
        "sem_id:i iselective:i type created_on created_by:i"
    ),
    "fee_master": (
        "fee_id:i fee_template_name acad_year:i program_id:i course_id:i campus_id:i "
        "application_fee:i course_fee:i Total_fee:i created_by:i created_on"
    ),
    "state_master": (
        "state_id:i state_name"
    ),
    "city_master": (
        "city_id:i city_name state_id:i"
    ),
    "dept_master": (
        "dept_id:i dept_name"
    ),
    "designation_master": (
        "designation_id:i Designation_name"
    ),
    "emp_master": (
        "pk_id:i emp_id emp_fristname emp_middlename emp_familyname emp_dob "
        "nationality bloodgroup gender emp_doa emp_doj employment_type qualification "
        "emp_designation department_name:i rep_man_1:i rep_man_2:i rep_man_3:i "
        "rep_man_4:i address state_id:i city:i pincode p_address p_state_id:i "
        "p_addresscity:i p_pincode emp_mobile1 emp_mobile2 emp_email1 emp_email2 "
        "Emp_photo entity:i campus:i status:i created_by:i created_on"
    ),
    "users": (
        "user_id:i emp_pkid:i user_name password Name email entity role_id "
        "other_roles status:i picture sign login_session password_status:i created_on"
    ),
    "student_master": (
        "pk_id:i application_form_id acad_year student_name father_name mother_name "
        "gender dob category:i study_medium Nationality religion caste mother_tongue "
        "blood_group institue_id:i degree_id:i program_id:i course_id:i campus_id:i "
        "address1 address1_stateid address1_cityid address1_pincode address2 "
        "address2_stateid:i address2_cityid:i address2_pincode s_mobile f_mobile "
        "m_mobile s_mail inst_mail f_mail m_mail f_employed f_occup m_occup f_income "
        "student_aadhar passport_no pp_val visa_val parent_interests created_on "
        "created_by:i status:i active_status:i s_password expiry_date p_password "
        "password_status:i"
    ),
    "student_enrollmentdata": (
        "enrollment_id:i student_id:i acad_year:i program_id:i course_id:i sem_id:i "
        "campus_id:i batch_id:i elective_subjects fee_id:i addfee:i entry_date "
        "entry_userid:i enrollment_status:i"
    ),
    "extradata": (
        "pkid:i student_id:i header_id:i regno_yearpassing school_college "
        "university_board certificate_no percent_obtained path"
    ),
    "pg_extardata": (
        "pkid:i student_id:i header_id:i regno_yearpassing school_college "
        "university_board certificate_no percent_obtained"
    ),
    "header_master": (
        "header_id:i header_name"
    ),
    "student_remarks": (
        "pkid:i student_id:i remarks created_by:i created_on"
    ),
    "logs": (
        "pkid:i type:i page remarks op_pkid created_by:i created_on"
    ),
    "student_installment": (
        "installment_id:i enrollment_id:i installment_type installment_date "
        "installment_amount installment_status:i created_by:i created_on"
    ),
    "student_concession": (
        "pk_id:i enroll_id:i concession_amount:i concession_remarks docpath "
        "c_status:i approver_id:i approver_remarks approver_date entry_date "
        "entry_user:i"
    ),
    "feecollection": (
        "pkid:i enroll_id campus_id:i installment_id:i receipt_no receipt_slno:i "
        "basic_fee:i CGST:i SGST:i IGST:i receipt_amount:i receipt_date "
        "Payment_mode:i instrument_ref_no instrument_date Bank_name receipt_status:i "
        "remarks pdf entry_user_id:i entry_date"
    ),
    "feecollection_penalty": (
        "pkid:i enroll_id campus_id:i installment_id:i receipt_no receipt_slno:i "
        "basic_fee:i CGST:i SGST:i IGST:i receipt_amount:i receipt_date "
        "Payment_mode:i instrument_ref_no instrument_date Bank_name receipt_status:i "
        "remarks pdf entry_user_id:i entry_date"
    ),
    "appln_feecollection": (
        "pkid:i student_id:i fee_id:i receipt_no receipt_slno:i basic_fee:i CGST:i "
        "SGST:i IGST:i receipt_amount:i receipt_date Payment_mode:i instrument_ref_no "
        "instrument_date Bank_name receipt_status:i pdf entry_user_id:i entry_date"
    ),
    "timetable_slots": (
        "slot_id:i acad_year:i fromTime toTime slot_title is_active:i"
    ),
    "classroom_master": (
        "classroom_id:i classroom_name campus_id:i"
    ),
    "holiday_calender_master": (
        "pkid:i holiday_date holiday_name holiday_type campus_id:i"
    ),
    "timetable_pub": (
        "pk_id:i batch_id:i slot_id:i sub_id:i instur_id:i day_id:i attendance_date "
        "classroom_id:i att_type:i att_status:i freeze_status:i updated_by:i updated_on "
        "remarks entry_date entry_uid:i"
    ),
    "attendance_master": (
        "pkid:i student_id tt_pub_slotid attendance created_on created_by"
    ),
    "marksentry": (
        "pkid:i studentid:i batchid:i semid:i subjectid:i iamax:i iamarks:i eamax:i eamarks:i "
        "publish:i created_by:i created_on"
    ),
    "assignment_master": (
        "assignment_id:i acad_year:i assignment_name assmentype attachment subject_id:i "
        "batch_id:i max_marks:i created_by:i created_on"
    ),
    "assignment_mapping": (
        "pk_id:i assignment_id:i student_id:i batch_id:i s_datetime e_datetime created_by:i "
        "created_on"
    ),
    "assignment_studentmarks": (
        "pk_id:i assignment_id:i student_id:i attachment marks:i remarks status:i created_by:i "
        "created_on"
    ),
    "courseware_master": (
        "ctopic_id:i ctopic_name acad_year:i batch_id:i subject_id:i created_by:i created_on"
    ),
    "courseware_mapping": (
        "pk_id:i ctopic_id:i student_id:i batch_id:i s_datetime e_datetime created_by:i created_on"
    ),
    "courseware_attachment": (
        "pk_id:i ctopic_id:i attachment attachment_name created_by:i created_on"
    ),
    "test_master": (
        "test_id:i test_name test_instructions test_marks test_time:i acad_year:i program_id:i "
        "subject_id:i created_by:i created_on"
    ),
    "test_questions": (
        "qns_id:i test_id:i qns_desc option1 option2 option3 option4 answer_key pos_mark qns_type "
        "created_by:i created_on"
    ),
    "test_mapping": (
        "pk_id:i test_id:i student_id:i batch_id:i s_datetime e_datetime status:i created_by:i "
        "created_on"
    ),
    "student_test_response": (
        "pk_id:i student_id:i qns_id:i response marks created_on"
    ),
    "leads": (
        "pkid:i header acad_year name email phone alt_phone campus course course_reveal dob "
        "qualification how_did_you_know remarks source state city date utm_source utm_medium "
        "utm_campaign lead_status_id lead_assign:i created_by created_on"
    ),
    "lead_source": (
        "source_id:i source"
    ),
    "lead_feedback_master": (
        "feedback_id:i feedback_name"
    ),
    "lead_followup": (
        "pkid:i lead_id:i followup_date followup_remarks lead_feedback:i next_followup_date "
        "followup_assign:i created_by:i created_on"
    ),
    "lead_activity": (
        "pkid:i lead_id:i activity_remarks created_by:i created_on"
    ),
    "instur_program_sem_sub": (
        "pk_id:i instur_id:i program_id:i sem_id:i sub_id:i entry_uid:i entry_date"
    ),
    "leave_types": (
        "leave_type_id:i leave_type_name leave_type_shortname"
    ),
    "emp_leaves_apply": (
        "pkid:i emp_id leave_fdate leave_fdate_session:i leave_tdate leave_count leave_type:i "
        "applied_on emp_leave_remarks approved_by manager_mail other_mail "
        "approver_leave_remarks approved_on leave_status"
    ),
    "student_leaves": (
        "pk_id:i student_id:i leave_date leave_edate student_remarks batch_mentor "
        "module_mentor othermail_1 othermail_2 approver_id:i approver_remarks "
        "approver_datetime status:i created_on"
    ),
    "emp_relieving": (
        "pkid:i emp_pkid:i remarks last_working_date rltype:i manager_1 remarks_1 created_1 "
        "manager_2 remarks_2 created_2 manager_3 remarks_3 created_3 manager_4 remarks_4 "
        "created_4 status:i created_on"
    ),
    "task_master": (
        "pkid:i task_name task_remarks task_assign:i task_assign_remarks task_complete_date "
        "task_enddate status:i created_by:i created_on"
    ),
    "faculty_daily_report": (
        "pkid:i fdid:i rep_description faculty_id:i rep_date rep_hour created_on"
    ),
    "admin_daily_report": (
        "pkid:i user_id:i rep_date slot1 slot2 created_on"
    ),
    "awards_portfolio": (
        "pkid:i studentid:i batchid:i awards portfolio remarks created_by:i created_on"
    ),
}
