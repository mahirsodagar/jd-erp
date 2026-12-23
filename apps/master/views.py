from django.db.models import ProtectedError, Q
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import HasPerm, scope_campuses

from .models import (
    AcademicYear, Batch, Campus, City, Classroom, Course, CurriculumMapping,
    Degree, FeeTemplate, Institute, LeadSource, Program, Semester,
    State, Subject, TimeSlot, University,
)
from .serializers import (
    AcademicYearSerializer,
    BatchSerializer,
    CampusSerializer,
    CitySerializer,
    ClassroomSerializer,
    CourseSerializer,
    CurriculumMappingSerializer,
    DegreeSerializer,
    FeeTemplateSerializer,
    InstituteSerializer,
    LeadSourceSerializer,
    ProgramSerializer,
    SemesterSerializer,
    StateSerializer,
    SubjectSerializer,
    TimeSlotSerializer,
    UniversitySerializer,
)


class _MasterDetailMixin:
    model = None
    serializer = None
    perm = None

    def _obj(self, pk):
        return get_object_or_404(self.model, pk=pk)

    def get(self, request, pk):
        return Response(self.serializer(self._obj(pk)).data)

    def patch(self, request, pk):
        obj = self._obj(pk)
        s = self.serializer(obj, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(self.serializer(obj).data)

    def delete(self, request, pk):
        obj = self._obj(pk)
        obj.is_active = False
        obj.save(update_fields=["is_active"])
        return Response(status=status.HTTP_204_NO_CONTENT)


# --- Campus -------------------------------------------------------------

class CampusListCreateView(APIView):
    permission_classes = [IsAuthenticated, HasPerm]
    perm_base = "master.campus"

    def get(self, request):
        # `master.campus.view_own_only` narrows to the user's campuses.
        qs = scope_campuses(Campus.objects.all(), request.user)
        if request.query_params.get("active") == "1":
            qs = qs.filter(is_active=True)
        return Response(
            CampusSerializer(qs, many=True, context={"request": request}).data,
        )

    def post(self, request):
        s = CampusSerializer(data=request.data, context={"request": request})
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data, status=status.HTTP_201_CREATED)


class CampusDetailView(_MasterDetailMixin, APIView):
    """Overrides the mixin's read/write so `image_url` can be built —
    the serializer needs `request` in context to absolutise it."""

    permission_classes = [IsAuthenticated, HasPerm]
    perm_base = "master.campus"
    model = Campus
    serializer = CampusSerializer

    def _obj(self, pk):
        # Own-campus-only users cannot open another campus's record.
        return get_object_or_404(
            scope_campuses(Campus.objects.all(), self.request.user), pk=pk,
        )

    def get(self, request, pk):
        return Response(
            CampusSerializer(self._obj(pk), context={"request": request}).data,
        )

    def patch(self, request, pk):
        obj = self._obj(pk)
        s = CampusSerializer(
            obj, data=request.data, partial=True, context={"request": request},
        )
        s.is_valid(raise_exception=True)
        s.save()
        return Response(CampusSerializer(obj, context={"request": request}).data)


class CampusProgramsView(APIView):
    """List the programs offered at a specific campus.
    Used by the Add Lead form to filter the program dropdown."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        campus = get_object_or_404(Campus, pk=pk)
        qs = campus.programs.filter(is_active=True)
        return Response(ProgramSerializer(qs, many=True).data)


class CampusOptionsView(APIView):
    """Every active campus, for pickers on pages whose users hold no
    `master.campus` key (Flags & Stars, for one). Deriving the list from
    the staff directory instead hid any campus with no active employee
    on file. Id / name / code only."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        u = request.user
        if getattr(u, "student", None) is not None and not u.is_superuser:
            return Response({"detail": "Permission denied."},
                            status=status.HTTP_403_FORBIDDEN)
        # `master.campus.view_own_only` narrows to the user's campuses.
        qs = scope_campuses(
            Campus.objects.filter(is_active=True), u,
        ).order_by("name")
        return Response([
            {"id": c.id, "name": c.name, "code": c.code} for c in qs
        ])


# --- Program ------------------------------------------------------------

class ProgramListCreateView(APIView):
    """Programs. The read is OPEN to any authenticated user, like every
    other picker list (see `_ListCreateBase`): the Closing Report, Module
    End Report, timetable and enrolment pages all need the program list
    and most of their users hold no `master.program` key (faculty got a
    403 here, 2026-11-26). Create / edit / delete stay gated."""

    perm_base = "master.program"

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated()]
        return [IsAuthenticated(), HasPerm()]

    def get(self, request):
        qs = Program.objects.all()
        if request.query_params.get("active") == "1":
            qs = qs.filter(is_active=True)
        if cid := request.query_params.get("campus"):
            qs = qs.filter(campuses__id=cid)
        return Response(ProgramSerializer(qs, many=True).data)

    def post(self, request):
        s = ProgramSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data, status=status.HTTP_201_CREATED)


class ProgramDetailView(_MasterDetailMixin, APIView):
    permission_classes = [IsAuthenticated, HasPerm]
    perm_base = "master.program"
    model = Program
    serializer = ProgramSerializer


# --- Lead Source --------------------------------------------------------

# --- Institute ----------------------------------------------------------

class InstituteListCreateView(APIView):
    permission_classes = [IsAuthenticated, HasPerm]
    perm_base = "master.institute"

    def get(self, request):
        qs = Institute.objects.all()
        if request.query_params.get("active") == "1":
            qs = qs.filter(is_active=True)
        return Response(
            InstituteSerializer(qs, many=True,
                                context={"request": request}).data,
        )

    def post(self, request):
        s = InstituteSerializer(data=request.data,
                                context={"request": request})
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data, status=status.HTTP_201_CREATED)


class InstituteDetailView(_MasterDetailMixin, APIView):
    """Overrides the mixin's read/write so `logo_url` can be built —
    the serializer needs `request` in context to absolutise it.

    No DELETE: an institute can only be disabled (PATCH is_active=false)
    — see `Institute` for why. Overriding to 405 rather than inheriting
    the mixin's deactivate-on-DELETE keeps "delete" out of the API
    surface altogether.
    """

    permission_classes = [IsAuthenticated, HasPerm]
    perm_base = "master.institute"
    model = Institute
    serializer = InstituteSerializer
    http_method_names = ["get", "patch", "head", "options"]

    def delete(self, request, pk):  # pragma: no cover - unreachable
        return Response(
            {"detail": "Institutes cannot be deleted; disable them instead."},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def get(self, request, pk):
        return Response(
            InstituteSerializer(self._obj(pk),
                                context={"request": request}).data,
        )

    def patch(self, request, pk):
        obj = self._obj(pk)
        s = InstituteSerializer(
            obj, data=request.data, partial=True,
            context={"request": request},
        )
        s.is_valid(raise_exception=True)
        s.save()
        return Response(
            InstituteSerializer(obj, context={"request": request}).data,
        )


# --- State --------------------------------------------------------------

class StateListView(APIView):
    """Read-only for everyone authenticated; CRUD requires perm."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        return Response(StateSerializer(State.objects.all(), many=True).data)


class StateManageView(APIView):
    permission_classes = [IsAuthenticated, HasPerm]
    perm_base = "master.state"

    def post(self, request):
        s = StateSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data, status=status.HTTP_201_CREATED)


class StateDetailView(_MasterDetailMixin, APIView):
    """Reads open like the list above; writes need `master.state.*`."""

    perm_base = "master.state"
    model = State
    serializer = StateSerializer

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated()]
        return [IsAuthenticated(), HasPerm()]


# --- City ---------------------------------------------------------------

class CityListCreateView(APIView):
    """List filterable by state; create requires perm."""

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated()]
        from rest_framework.permissions import IsAuthenticated as _IA
        return [_IA(), HasPerm()]

    perm_base = "master.city"

    def get(self, request):
        qs = City.objects.select_related("state")
        if v := request.query_params.get("state"):
            qs = qs.filter(state_id=v)
        if request.query_params.get("active") == "1":
            qs = qs.filter(is_active=True)
        return Response(CitySerializer(qs, many=True).data)

    def post(self, request):
        s = CitySerializer(data=request.data)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data, status=status.HTTP_201_CREATED)


class CityDetailView(_MasterDetailMixin, APIView):
    """Reads open like the list above; writes need `master.city.*`."""

    perm_base = "master.city"

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated()]
        return [IsAuthenticated(), HasPerm()]
    model = City
    serializer = CitySerializer


# --- Academic / cohort masters -----------------------------------------
#
# All read-open to any authenticated user (so dropdowns work),
# CUD requires the relevant manage perm.

class _ListCreateBase(APIView):
    """Reference-data list + create.

    Reads are OPEN to any authenticated user by design: these lists feed
    dropdowns all over the app (the schedule builder needs subjects and
    classrooms, enrolment needs batches and semesters, and so on), so
    gating them would break pickers for everyone without master keys.
    Consequently these resources carry no `.view` permission — only
    `add` / `edit` / `delete`, which are enforced here.

    Fee templates are the exception: they are pricing data, not picker
    data, and gate their reads (see `FeeTemplateListCreateView`).
    """

    model = None
    serializer = None
    required_perm = ""

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated()]
        return [IsAuthenticated(), HasPerm()]

    def get(self, request):
        qs = self.model.objects.all()
        if request.query_params.get("active") == "1" and hasattr(self.model, "is_active"):
            qs = qs.filter(is_active=True)
        return Response(self.serializer(qs, many=True).data)

    def post(self, request):
        s = self.serializer(data=request.data)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data, status=status.HTTP_201_CREATED)


class _DetailBase(APIView):
    """Detail counterpart of `_ListCreateBase` — same open-read rule."""

    model = None
    serializer = None
    required_perm = ""

    def get_permissions(self):
        if self.request.method == "GET":
            return [IsAuthenticated()]
        return [IsAuthenticated(), HasPerm()]

    def _obj(self, pk):
        return get_object_or_404(self.model, pk=pk)

    def get(self, request, pk):
        return Response(self.serializer(self._obj(pk)).data)

    def patch(self, request, pk):
        obj = self._obj(pk)
        s = self.serializer(obj, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data)

    def delete(self, request, pk):
        obj = self._obj(pk)
        if hasattr(obj, "is_active"):
            obj.is_active = False
            obj.save(update_fields=["is_active"])
        else:
            obj.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class AcademicYearListCreateView(_ListCreateBase):
    model = AcademicYear
    serializer = AcademicYearSerializer
    perm_base = "master.academicyear"


class AcademicYearDetailView(_DetailBase):
    model = AcademicYear
    serializer = AcademicYearSerializer
    perm_base = "master.academicyear"


class DegreeListCreateView(_ListCreateBase):
    model = Degree
    serializer = DegreeSerializer
    perm_base = "master.degree"


class DegreeDetailView(_DetailBase):
    model = Degree
    serializer = DegreeSerializer
    perm_base = "master.degree"


class CourseListCreateView(_ListCreateBase):
    model = Course
    serializer = CourseSerializer
    perm_base = "master.course"


class CourseDetailView(_DetailBase):
    model = Course
    serializer = CourseSerializer
    perm_base = "master.course"


class CurriculumMappingListCreateView(_ListCreateBase):
    """Subject ↔ (program, semester, instructor) mapping.

    Filterable by `program`, `semester`, `subject` and `instructor` —
    the subject dropdowns filter on program (and, for the faculty view,
    on instructor too), exactly as legacy `instur_program_sem_sub` did.
    """

    model = CurriculumMapping
    serializer = CurriculumMappingSerializer
    perm_base = "master.curriculum"

    def get(self, request):
        qs = (CurriculumMapping.objects
              .select_related("program", "semester", "subject", "instructor"))
        if request.query_params.get("active") == "1":
            qs = qs.filter(is_active=True)
        for param in ("program", "semester", "subject", "instructor"):
            value = request.query_params.get(param)
            if value:
                qs = qs.filter(**{f"{param}_id": value})
        return Response(self.serializer(qs, many=True).data)

    def post(self, request):
        s = self.serializer(data=request.data)
        s.is_valid(raise_exception=True)
        s.save(created_by=request.user)
        return Response(s.data, status=status.HTTP_201_CREATED)


class CurriculumMappingDetailView(_DetailBase):
    model = CurriculumMapping
    serializer = CurriculumMappingSerializer
    perm_base = "master.curriculum"


class SemesterListCreateView(_ListCreateBase):
    """Semesters, filterable by `program`.

    A semester belongs to one program, so every picker that offers
    semesters must first know which program it is picking within.
    """

    model = Semester
    serializer = SemesterSerializer
    perm_base = "master.semester"

    def get(self, request):
        qs = Semester.objects.select_related("program")
        if request.query_params.get("active") == "1":
            qs = qs.filter(is_active=True)
        if program := request.query_params.get("program"):
            qs = qs.filter(program_id=program)
        return Response(self.serializer(qs, many=True).data)


class SemesterDetailView(_DetailBase):
    model = Semester
    serializer = SemesterSerializer
    perm_base = "master.semester"


class BatchListCreateView(_ListCreateBase):
    model = Batch
    serializer = BatchSerializer
    perm_base = "master.batch"

    def get(self, request):
        qs = Batch.objects.select_related("program", "campus", "academic_year", "mentor")
        if v := request.query_params.get("program"):
            qs = qs.filter(program_id=v)
        if v := request.query_params.get("campus"):
            qs = qs.filter(campus_id=v)
        if v := request.query_params.get("academic_year"):
            qs = qs.filter(academic_year_id=v)
        if request.query_params.get("active") == "1":
            qs = qs.filter(is_active=True)
        return Response(BatchSerializer(qs, many=True).data)


class BatchDetailView(_DetailBase):
    model = Batch
    serializer = BatchSerializer
    perm_base = "master.batch"


class UniversityListCreateView(_ListCreateBase):
    """Degree-awarding bodies. Reads open like the other pickers."""

    model = University
    serializer = UniversitySerializer
    perm_base = "master.university"


class UniversityDetailView(_DetailBase):
    model = University
    serializer = UniversitySerializer
    perm_base = "master.university"


class SubjectListCreateView(_ListCreateBase):
    """Subjects, filterable by `program` and `semester`.

    That pair is what the timetable's subject dropdown narrows on, the
    same way the PHP schedule screen did:

        select * from subject_master
        where program_id = <program> and sem_id = <sem>
    """

    model = Subject
    serializer = SubjectSerializer
    perm_base = "master.subject"

    def get(self, request):
        qs = Subject.objects.select_related("program", "semester")
        params = request.query_params
        if params.get("active") == "1":
            qs = qs.filter(is_active=True)
        elif params.get("active") == "0":
            qs = qs.filter(is_active=False)
        for param in ("program", "semester"):
            value = params.get(param)
            if value:
                qs = qs.filter(**{f"{param}_id": value})
        if params.get("elective") in ("0", "1"):
            qs = qs.filter(is_elective=params["elective"] == "1")
        if q := params.get("q", "").strip():
            qs = qs.filter(Q(name__icontains=q) | Q(code__icontains=q))
        return Response(self.serializer(qs, many=True).data)


class SubjectDetailView(_DetailBase):
    """`DELETE` deactivates, like every master row. `DELETE ?hard=1`
    removes the row for good — only allowed while nothing references
    it, so a subject with timetable, marks, curriculum etc. history
    can only ever be deactivated."""

    model = Subject
    serializer = SubjectSerializer
    perm_base = "master.subject"

    def delete(self, request, pk):
        if request.query_params.get("hard") != "1":
            return super().delete(request, pk)
        obj = self._obj(pk)
        if _subject_is_chosen_elective(obj.pk):
            return Response(
                {"detail": "Students have chosen this elective. "
                           "Deactivate it instead."},
                status=status.HTTP_409_CONFLICT,
            )
        try:
            obj.delete()
        except ProtectedError as exc:
            used_in = sorted({
                o._meta.verbose_name_plural for o in exc.protected_objects
            })
            return Response(
                {"detail": f"Subject is in use ({', '.join(used_in)}). "
                           "Deactivate it instead."},
                status=status.HTTP_409_CONFLICT,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)


class SubjectImportView(APIView):
    """Bulk create/update subjects from a CSV — see `subject_import`.

    POST multipart `file`. With `dry_run=1` only the per-row plan is
    returned; without it the file is re-validated and written, all or
    nothing. Rows that update an existing subject also need
    `master.subject.edit`.
    """

    permission_classes = [IsAuthenticated, HasPerm]
    required_perm = "master.subject.add"

    def post(self, request):
        from . import subject_import as imp

        upload = request.FILES.get("file")
        if not upload:
            return Response({"detail": "Attach a CSV file as `file`."},
                            status=status.HTTP_400_BAD_REQUEST)
        if upload.size > 2 * 1024 * 1024:
            return Response({"detail": "File is larger than 2 MB."},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            results = imp.plan(imp.read_rows(upload.read()))
        except imp.ImportFileError as exc:
            return Response({"detail": str(exc)},
                            status=status.HTTP_400_BAD_REQUEST)

        summary = imp.summarise(results)
        body = {"summary": summary,
                "rows": [r.as_dict() for r in results],
                "applied": False}
        dry_run = str(request.data.get("dry_run", "")).lower() in ("1", "true")
        if dry_run:
            return Response(body)

        if summary["error"]:
            body["detail"] = f"{summary['error']} row(s) have errors; nothing was imported."
            return Response(body, status=status.HTTP_400_BAD_REQUEST)
        user = request.user
        if summary["update"] and not (
            user.is_superuser
            or user.roles.filter(permissions__key="master.subject.edit").exists()
        ):
            body["detail"] = ("This file updates existing subjects, which "
                              "needs the subject edit permission.")
            return Response(body, status=status.HTTP_403_FORBIDDEN)

        imp.apply(results)
        body["applied"] = True
        return Response(body)


def _subject_is_chosen_elective(subject_id):
    """`Enrollment.elective_subjects` is free text of subject ids, not an
    FK, so PROTECT can't guard it — check it by hand."""
    from apps.academics.attendance_service import _elective_ids
    from apps.admissions.models import Enrollment

    wanted = str(subject_id)
    raws = (
        Enrollment.objects.exclude(elective_subjects="")
        .values_list("elective_subjects", flat=True)
    )
    return any(wanted in _elective_ids(raw) for raw in raws)


class ClassroomListCreateView(_ListCreateBase):
    model = Classroom
    serializer = ClassroomSerializer
    perm_base = "master.classroom"

    def get(self, request):
        qs = Classroom.objects.select_related("campus")
        if v := request.query_params.get("campus"):
            qs = qs.filter(campus_id=v)
        if request.query_params.get("active") == "1":
            qs = qs.filter(is_active=True)
        return Response(ClassroomSerializer(qs, many=True).data)


class ClassroomDetailView(_DetailBase):
    model = Classroom
    serializer = ClassroomSerializer
    perm_base = "master.classroom"


class TimeSlotListCreateView(_ListCreateBase):
    model = TimeSlot
    serializer = TimeSlotSerializer
    perm_base = "master.timeslot"

    def get(self, request):
        # `academic_year` used to be a filter here; slots are shared
        # across years now, so the param is accepted and ignored.
        # `?campus=` gives that campus's slots plus the old ones that
        # have no campus (offered everywhere).
        qs = TimeSlot.objects.select_related("campus")
        if v := request.query_params.get("campus"):
            qs = qs.filter(Q(campus_id=v) | Q(campus__isnull=True))
        if request.query_params.get("active") == "1":
            qs = qs.filter(is_active=True)
        return Response(TimeSlotSerializer(qs, many=True).data)


class TimeSlotDetailView(_DetailBase):
    model = TimeSlot
    serializer = TimeSlotSerializer
    perm_base = "master.timeslot"


class FeeTemplateListCreateView(_ListCreateBase):
    """Pricing data, not picker data — reads are gated too, unlike the
    other reference lists on `_ListCreateBase`."""

    permission_classes = [IsAuthenticated, HasPerm]
    model = FeeTemplate
    serializer = FeeTemplateSerializer
    perm_base = "master.feetemplate"

    def get_permissions(self):
        return [IsAuthenticated(), HasPerm()]

    def get(self, request):
        qs = FeeTemplate.objects.select_related(
            "academic_year", "campus", "program",
        )
        if v := request.query_params.get("academic_year"):
            qs = qs.filter(academic_year_id=v)
        if v := request.query_params.get("campus"):
            qs = qs.filter(campus_id=v)
        if v := request.query_params.get("program"):
            qs = qs.filter(program_id=v)
        if request.query_params.get("active") == "1":
            qs = qs.filter(is_active=True)
        return Response(FeeTemplateSerializer(qs, many=True).data)


class FeeTemplateDetailView(_DetailBase):
    """Reads gated — see `FeeTemplateListCreateView`."""

    model = FeeTemplate
    serializer = FeeTemplateSerializer
    perm_base = "master.feetemplate"

    def get_permissions(self):
        return [IsAuthenticated(), HasPerm()]


# --- Lead Source --------------------------------------------------------

class LeadSourceOptionsView(APIView):
    """Active lead sources for pickers on pages whose users hold no
    `master.source` key — the Leads list "Source" filter (2026-11-30).
    Id / name only."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        u = request.user
        if getattr(u, "student", None) is not None and not u.is_superuser:
            return Response({"detail": "Permission denied."},
                            status=status.HTTP_403_FORBIDDEN)
        qs = LeadSource.objects.filter(is_active=True).order_by("sort_order", "name")
        return Response([{"id": s.id, "name": s.name} for s in qs])


class LeadSourceListCreateView(APIView):
    permission_classes = [IsAuthenticated, HasPerm]
    perm_base = "master.source"

    def get(self, request):
        qs = LeadSource.objects.all()
        if request.query_params.get("active") == "1":
            qs = qs.filter(is_active=True)
        return Response(LeadSourceSerializer(qs, many=True).data)

    def post(self, request):
        s = LeadSourceSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data, status=status.HTTP_201_CREATED)


class LeadSourceDetailView(_MasterDetailMixin, APIView):
    permission_classes = [IsAuthenticated, HasPerm]
    perm_base = "master.source"
    model = LeadSource
    serializer = LeadSourceSerializer
