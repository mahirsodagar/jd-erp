"""Import of the old PHP ERP. Rules: deploy/LEGACY_IMPORT_MAPPING.md."""
from . import (
    academics, alumni, coursework, fees, files, leads, masters, records, staff, students, timetable,
)

#: Run order; each step needs the ones before it.
STEPS = {
    "masters": masters.run,        # years, campuses, programs, program years
    "staff": staff.run,            # employees, login names
    "academics": academics.run,    # batches, subjects, fee plans
    "students": students.run,      # students, documents, remarks
    "enrollments": students.run_enrollments,
    "logins": students.run_logins,
    "fees": fees.run,
    "timetable": timetable.run,    # time slots, classrooms, holidays, classes
    "attendance": timetable.run_attendance,
    "coursework": coursework.run,  # marks, assignments, courseware, tests
    "alumni": alumni.run,          # Alumni page; needs the marks
    "leads": leads.run,            # leads, follow-ups, activity
    "records": records.run,        # leaves, daily reports, tasks, awards
    "files": files.run,            # photos and documents
}
