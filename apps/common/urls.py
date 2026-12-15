from django.urls import path

from .legacy_archive import LegacyArchiveDownloadView, LegacyArchiveListView
from .views import UploadTestView

urlpatterns = [
    path("upload-test/", UploadTestView.as_view(), name="upload-test"),
    # Admin > Legacy Archive: old-ERP data that was not imported.
    path("legacy-archive/", LegacyArchiveListView.as_view(), name="legacy-archive"),
    path("legacy-archive/<slug:key>/", LegacyArchiveDownloadView.as_view(),
         name="legacy-archive-download"),
]
