from django.urls import path

from .bulk_message import LeadBulkMessageView
from .exam_views import (
    ExamAttemptDetailView,
    ExamAttemptGradeView,
    ExamAttemptSendLinkView,
    ExamAttemptsListView,
    ExamCloseView,
    ExamDetailView,
    ExamListCreateView,
    ExamMapView,
    ExamPublishView,
    ExamQuestionDetailView,
    ExamQuestionListCreateView,
    ExamReportView,
    ExamResponseReviewView,
    ExamSendLinksView,
    LeadExamAttemptsView,
)
from .mail_views import (
    InboundEmailCreateLeadView,
    InboundEmailDetailView,
    InboundEmailFetchNowView,
    InboundEmailIgnoreView,
    InboundEmailListView,
    InboundEmailRetryView,
    InboundEmailSummaryView,
    LeadMailRuleDetailView,
    LeadMailRuleListCreateView,
)
from .followup_report import FollowupReportView, FollowupsDueTodayView
from .reports import (
    ConversionFunnelView,
    CounsellorLeaderboardView,
    CoursewiseRevenueView,
    DuplicateFrequencyView,
    FeedbackReportView,
    LeadUserReportView,
    LostLeadAnalysisView,
    SummaryView,
    TimePerStageView,
)
from .views import (
    LeadApplicationCloseView,
    LeadApplicationFeeReceiptPdfView,
    LeadApplicationOpenView,
    LeadCommunicationListCreateView,
    LeadDetailView,
    LeadFollowupDetailView,
    LeadFollowupListCreateView,
    LeadHistoryView,
    LeadImportView,
    LeadIntakeView,
    LeadListCreateView,
    LeadPromoteView,
    LeadReassignView,
    LeadClearFeePaidView,
    LeadMarkFeePaidView,
    LeadSendApplicationLinkView,
    LeadSendFeeLinkView,
    LeadSendWelcomeView,
    LeadStatusView,
    CounsellorDetailView,
    CounsellorEligibleEmployeesView,
    CounsellorListCreateView,
    CounsellorOptionsView,
)

urlpatterns = [
    path("intake/", LeadIntakeView.as_view(), name="lead-intake"),
    path("import/", LeadImportView.as_view(), name="lead-import"),
    path("bulk-message/", LeadBulkMessageView.as_view(), name="lead-bulk-message"),

    # F.3 — counsellors (one flat list; employees promoted to counsellor)
    path("counsellors/", CounsellorListCreateView.as_view(), name="counsellor-list-create"),
    # Static segments before <int:pk> so they aren't shadowed.
    path("counsellors/eligible/", CounsellorEligibleEmployeesView.as_view(), name="counsellor-eligible"),
    path("counsellors/options/", CounsellorOptionsView.as_view(), name="counsellor-options"),
    path("counsellors/<int:pk>/", CounsellorDetailView.as_view(), name="counsellor-detail"),

    # Email Inbox — leads read from the lead mailbox over IMAP.
    path("mail/", InboundEmailListView.as_view(), name="lead-mail-list"),
    path("mail/summary/", InboundEmailSummaryView.as_view(), name="lead-mail-summary"),
    path("mail/fetch/", InboundEmailFetchNowView.as_view(), name="lead-mail-fetch"),
    path("mail/rules/", LeadMailRuleListCreateView.as_view(), name="lead-mail-rules"),
    path("mail/rules/<int:pk>/", LeadMailRuleDetailView.as_view(), name="lead-mail-rule-detail"),
    path("mail/<int:pk>/", InboundEmailDetailView.as_view(), name="lead-mail-detail"),
    path("mail/<int:pk>/retry/", InboundEmailRetryView.as_view(), name="lead-mail-retry"),
    path("mail/<int:pk>/ignore/", InboundEmailIgnoreView.as_view(), name="lead-mail-ignore"),
    path("mail/<int:pk>/create/", InboundEmailCreateLeadView.as_view(), name="lead-mail-create"),

    # F.6 — reports
    path("reports/funnel/", ConversionFunnelView.as_view(), name="report-funnel"),
    path("reports/leaderboard/", CounsellorLeaderboardView.as_view(), name="report-leaderboard"),
    path("reports/time-per-stage/", TimePerStageView.as_view(), name="report-time-per-stage"),
    path("reports/lost-analysis/", LostLeadAnalysisView.as_view(), name="report-lost"),
    path("reports/coursewise-revenue/", CoursewiseRevenueView.as_view(), name="report-coursewise"),
    path("reports/duplicates/", DuplicateFrequencyView.as_view(), name="report-duplicates"),
    path("reports/summary/", SummaryView.as_view(), name="report-summary"),
    # Legacy reports.php tabs "Lead User Reports" / "Feedback Reports"
    path("reports/user-report/", LeadUserReportView.as_view(), name="report-user"),
    path("reports/feedback/", FeedbackReportView.as_view(), name="report-feedback"),
    # Follow-up Report (legacy followupreport.php), 2026-11-30
    path("reports/followups/", FollowupReportView.as_view(), name="report-followups"),
    path("reports/followups/due-today/", FollowupsDueTodayView.as_view(),
         name="report-followups-due-today"),

    # Entrance Exams — authoring, mapping, attempts, review.
    path("exams/", ExamListCreateView.as_view(), name="exam-list-create"),
    path("exams/<int:pk>/", ExamDetailView.as_view(), name="exam-detail"),
    path("exams/<int:pk>/publish/", ExamPublishView.as_view(),
         name="exam-publish"),
    path("exams/<int:pk>/close/", ExamCloseView.as_view(), name="exam-close"),
    path("exams/<int:pk>/questions/", ExamQuestionListCreateView.as_view(),
         name="exam-question-list-create"),
    path("exams/<int:pk>/map/", ExamMapView.as_view(), name="exam-map"),
    path("exams/<int:pk>/attempts/", ExamAttemptsListView.as_view(),
         name="exam-attempts"),
    path("exams/<int:pk>/report/", ExamReportView.as_view(),
         name="exam-report"),
    # Bulk email to the SELECTED attempts only (explicit attempt_ids).
    path("exams/<int:pk>/send-links/", ExamSendLinksView.as_view(),
         name="exam-send-links"),
    path("exam-questions/<int:pk>/", ExamQuestionDetailView.as_view(),
         name="exam-question-detail"),
    path("exam-attempts/<int:pk>/", ExamAttemptDetailView.as_view(),
         name="exam-attempt-detail"),
    path("exam-attempts/<int:pk>/send-link/",
         ExamAttemptSendLinkView.as_view(), name="exam-attempt-send-link"),
    # Save all marks + decide Pass / Fail in one go (grading page).
    path("exam-attempts/<int:pk>/grade/",
         ExamAttemptGradeView.as_view(), name="exam-attempt-grade"),
    path("exam-responses/<int:pk>/review/", ExamResponseReviewView.as_view(),
         name="exam-response-review"),

    path("", LeadListCreateView.as_view(), name="lead-list-create"),
    path("<int:pk>/", LeadDetailView.as_view(), name="lead-detail"),
    path("<int:pk>/status/", LeadStatusView.as_view(), name="lead-status"),
    path("<int:pk>/reassign/", LeadReassignView.as_view(), name="lead-reassign"),
    path("<int:pk>/promote/", LeadPromoteView.as_view(), name="lead-promote"),
    path("<int:pk>/history/", LeadHistoryView.as_view(), name="lead-history"),

    path("<int:pk>/send-application-link/",
         LeadSendApplicationLinkView.as_view(), name="lead-send-application-link"),
    path("<int:pk>/send-fee-link/",
         LeadSendFeeLinkView.as_view(), name="lead-send-fee-link"),
    path("<int:pk>/send-welcome/",
         LeadSendWelcomeView.as_view(), name="lead-send-welcome"),

    path("<int:pk>/mark-fee-paid/",
         LeadMarkFeePaidView.as_view(), name="lead-mark-fee-paid"),
    path("<int:pk>/clear-fee-paid/",
         LeadClearFeePaidView.as_view(), name="lead-clear-fee-paid"),
    path("<int:pk>/application-fee/receipt/pdf/",
         LeadApplicationFeeReceiptPdfView.as_view(),
         name="lead-application-fee-receipt-pdf"),

    # Counsellor closes / opens the student's self-fill application form.
    path("<int:pk>/application/close/",
         LeadApplicationCloseView.as_view(), name="lead-application-close"),
    path("<int:pk>/application/open/",
         LeadApplicationOpenView.as_view(), name="lead-application-open"),

    path("<int:pk>/followups/",
         LeadFollowupListCreateView.as_view(), name="lead-followup-list-create"),
    path("followups/<int:pk>/",
         LeadFollowupDetailView.as_view(), name="lead-followup-detail"),

    path("<int:pk>/communications/",
         LeadCommunicationListCreateView.as_view(), name="lead-communication-list-create"),

    # Entrance-exam attempts for a single lead (lead-detail panel).
    path("<int:pk>/exams/",
         LeadExamAttemptsView.as_view(), name="lead-exam-attempts"),
]
