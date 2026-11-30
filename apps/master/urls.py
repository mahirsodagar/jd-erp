from django.urls import path

from .dashboard_views import CampusBatchesView, CampusCardsView
from .views import (
    AcademicYearDetailView,
    AcademicYearListCreateView,
    BatchDetailView,
    BatchListCreateView,
    CampusDetailView,
    CampusListCreateView,
    CampusOptionsView,
    CampusProgramsView,
    CityDetailView,
    CityListCreateView,
    ClassroomDetailView,
    ClassroomListCreateView,
    CourseDetailView,
    CourseListCreateView,
    CurriculumMappingDetailView,
    CurriculumMappingListCreateView,
    DegreeDetailView,
    DegreeListCreateView,
    FeeTemplateDetailView,
    FeeTemplateListCreateView,
    InstituteDetailView,
    InstituteListCreateView,
    LeadSourceDetailView,
    LeadSourceListCreateView,
    LeadSourceOptionsView,
    ProgramDetailView,
    ProgramListCreateView,
    SemesterDetailView,
    SemesterListCreateView,
    StateDetailView,
    StateListView,
    StateManageView,
    SubjectDetailView,
    SubjectImportView,
    SubjectListCreateView,
    UniversityDetailView,
    UniversityListCreateView,
    TimeSlotDetailView,
    TimeSlotListCreateView,
)

urlpatterns = [
    # Dashboard campus cards + their batch-wise drill-down. Declared
    # before `campuses/<int:pk>/` so "dashboard" is never read as a pk.
    path("dashboard/campuses/", CampusCardsView.as_view(),
         name="dashboard-campus-cards"),
    path("dashboard/campuses/<int:pk>/batches/", CampusBatchesView.as_view(),
         name="dashboard-campus-batches"),

    path("institutes/", InstituteListCreateView.as_view(), name="institute-list-create"),
    path("institutes/<int:pk>/", InstituteDetailView.as_view(), name="institute-detail"),

    path("states/", StateListView.as_view(), name="state-list"),
    path("states/create/", StateManageView.as_view(), name="state-create"),
    path("states/<int:pk>/", StateDetailView.as_view(), name="state-detail"),

    path("cities/", CityListCreateView.as_view(), name="city-list-create"),
    path("cities/<int:pk>/", CityDetailView.as_view(), name="city-detail"),

    path("campuses/", CampusListCreateView.as_view(), name="campus-list-create"),
    path("campuses/options/", CampusOptionsView.as_view(), name="campus-options"),
    path("campuses/<int:pk>/", CampusDetailView.as_view(), name="campus-detail"),
    path("campuses/<int:pk>/programs/", CampusProgramsView.as_view(), name="campus-programs"),

    path("programs/", ProgramListCreateView.as_view(), name="program-list-create"),
    path("programs/<int:pk>/", ProgramDetailView.as_view(), name="program-detail"),

    path("lead-sources/options/", LeadSourceOptionsView.as_view(), name="lead-source-options"),
    path("lead-sources/", LeadSourceListCreateView.as_view(), name="lead-source-list-create"),
    path("lead-sources/<int:pk>/", LeadSourceDetailView.as_view(), name="lead-source-detail"),

    path("academic-years/", AcademicYearListCreateView.as_view(), name="academic-year-list-create"),
    path("academic-years/<int:pk>/", AcademicYearDetailView.as_view(), name="academic-year-detail"),

    path("degrees/", DegreeListCreateView.as_view(), name="degree-list-create"),
    path("degrees/<int:pk>/", DegreeDetailView.as_view(), name="degree-detail"),

    path("courses/", CourseListCreateView.as_view(), name="course-list-create"),
    path("courses/<int:pk>/", CourseDetailView.as_view(), name="course-detail"),

    path("curriculum/", CurriculumMappingListCreateView.as_view(), name="curriculum-list-create"),
    path("curriculum/<int:pk>/", CurriculumMappingDetailView.as_view(), name="curriculum-detail"),

    path("semesters/", SemesterListCreateView.as_view(), name="semester-list-create"),
    path("semesters/<int:pk>/", SemesterDetailView.as_view(), name="semester-detail"),

    path("batches/", BatchListCreateView.as_view(), name="batch-list-create"),
    path("batches/<int:pk>/", BatchDetailView.as_view(), name="batch-detail"),

    path("fee-templates/", FeeTemplateListCreateView.as_view(), name="fee-template-list-create"),
    path("fee-templates/<int:pk>/", FeeTemplateDetailView.as_view(), name="fee-template-detail"),

    path("universities/", UniversityListCreateView.as_view(), name="university-list-create"),
    path("universities/<int:pk>/", UniversityDetailView.as_view(), name="university-detail"),

    path("subjects/", SubjectListCreateView.as_view(), name="subject-list-create"),
    path("subjects/<int:pk>/", SubjectDetailView.as_view(), name="subject-detail"),
    path("subjects/import/", SubjectImportView.as_view(), name="subject-import"),

    path("classrooms/", ClassroomListCreateView.as_view(), name="classroom-list-create"),
    path("classrooms/<int:pk>/", ClassroomDetailView.as_view(), name="classroom-detail"),

    path("time-slots/", TimeSlotListCreateView.as_view(), name="time-slot-list-create"),
    path("time-slots/<int:pk>/", TimeSlotDetailView.as_view(), name="time-slot-detail"),
]
