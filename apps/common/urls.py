from django.urls import path

from .legacy_archive import (
    LegacyArchiveDownloadView, LegacyArchiveListView, LegacyCoursewareFilesView,
)
from .legacy_alumni import OldAlumniRecordView, OldAlumniSearchView
from .views import UploadTestView

urlpatterns = [
    path("upload-test/", UploadTestView.as_view(), name="upload-test"),
    # Alumni > Old Alumni: old_data_dump of the PHP ERP (legacy olddata.php).
    path("old-alumni/", OldAlumniSearchView.as_view(), name="old-alumni-search"),
    path("old-alumni/record/", OldAlumniRecordView.as_view(), name="old-alumni-record"),
    # Admin > Legacy Archive: old-ERP data that was not imported.
    path("legacy-archive/", LegacyArchiveListView.as_view(), name="legacy-archive"),
    path("legacy-archive/courseware-files/", LegacyCoursewareFilesView.as_view(),
         name="legacy-courseware-files"),
    path("legacy-archive/<slug:key>/", LegacyArchiveDownloadView.as_view(),
         name="legacy-archive-download"),
]
