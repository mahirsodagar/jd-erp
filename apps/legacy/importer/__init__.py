"""Import of the old PHP ERP. Rules: deploy/LEGACY_IMPORT_MAPPING.md."""
from . import academics, coursework, fees, files, leads, masters, staff, students, timetable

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
    "leads": leads.run,            # leads, follow-ups, activity
    "files": files.run,            # photos and documents
}
