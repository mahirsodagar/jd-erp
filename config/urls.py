from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path

from apps.admissions.public_views import PublicApplicationView
from apps.common.media_urls import SignedMediaView
from apps.leads.website_webhook import WebsiteLeadWebhookView
from apps.leads.exam_views import (
    PublicExamAttachmentDeleteView, PublicExamAttachmentView,
    PublicExamStartView, PublicExamSubmitView, PublicExamView,
)
from apps.payments.views import (
    ManualPayPageView, PayRedirectView, PayReturnView,
    PublicPaymentApplicationView, PublicPaymentReceiptView,
    RazorpayWebhookView, ShortApplicationLinkView, ShortManualPayView,
    ShortPayLinkView, SmartGatewayWebhookView,
)

urlpatterns = [
    # Signed, expiring links to stored files (nginx keeps /media/ internal).
    path("api/media/<str:token>/", SignedMediaView.as_view(), name="media-signed"),
    # Public, no-auth student application form (tokenized).
    path("api/public/application/<uuid:token>/",
         PublicApplicationView.as_view(), name="public-application"),
    # Public, no-auth entrance exam (tokenized per-attempt link).
    path("api/public/exam/<uuid:token>/",
         PublicExamView.as_view(), name="public-exam"),
    path("api/public/exam/<uuid:token>/start/",
         PublicExamStartView.as_view(), name="public-exam-start"),
    path("api/public/exam/<uuid:token>/submit/",
         PublicExamSubmitView.as_view(), name="public-exam-submit"),
    path("api/public/exam/<uuid:token>/attachments/",
         PublicExamAttachmentView.as_view(), name="public-exam-attachment"),
    path("api/public/exam/<uuid:token>/attachments/<int:pk>/",
         PublicExamAttachmentDeleteView.as_view(),
         name="public-exam-attachment-delete"),
    # Short links sent by SMS. `/a/` and `/p/` get registered on DLT: don't rename.
    path("a/<str:code>", ShortApplicationLinkView.as_view(), name="short-apply"),
    path("a/<str:code>/", ShortApplicationLinkView.as_view()),
    path("p/<str:code>", ShortPayLinkView.as_view(), name="short-pay"),
    path("p/<str:code>/", ShortPayLinkView.as_view()),
    path("p/<str:institute>/<str:amount>", ShortManualPayView.as_view(),
         name="short-pay-manual"),
    # Public, no-auth manual-payment page (UPI QR + bank details) — what
    # the fee SMS/email points at when the fee has no online route.
    path("api/public/pay/manual/<str:institute>/",
         ManualPayPageView.as_view(), name="public-pay-manual"),
    # Public, no-auth pay link — what the fee SMS/email points at. Mints a
    # SmartGateway session on click and 302s to the hosted payment page,
    # so the URL in the student's SMS never goes stale.
    path("api/public/pay/<uuid:token>/",
         PayRedirectView.as_view(), name="public-pay"),
    # SmartGateway's return_url — where the payer's browser lands after.
    path("api/public/pay/<uuid:token>/return/",
         PayReturnView.as_view(), name="public-pay-return"),
    # The payer's own copy of the receipt, offered on the result page.
    path("api/public/pay/<uuid:token>/receipt/",
         PublicPaymentReceiptView.as_view(), name="public-pay-receipt"),
    # The application form, offered on the result page once the fee is paid.
    path("api/public/pay/<uuid:token>/application/",
         PublicPaymentApplicationView.as_view(), name="public-pay-application"),
    # SmartGateway webhook. No JWT — authenticated by the Basic
    # credentials configured in the SmartGateway dashboard.
    path("api/public/smartgateway/webhook/",
         SmartGatewayWebhookView.as_view(), name="smartgateway-webhook"),
    # Razorpay webhook (JDIFT registration fee). No JWT — authenticated by
    # the X-Razorpay-Signature HMAC over the body.
    path("api/public/razorpay/webhook/",
         RazorpayWebhookView.as_view(), name="razorpay-webhook"),
    # Website (WordPress Forminator) lead webhook — port of the legacy
    # admin.jediiians.com/webhooks/webhook.php. Key via X-API-Key or ?key=.
    path("api/public/website-lead/",
         WebsiteLeadWebhookView.as_view(), name="website-lead-webhook"),
    path("api/", include("apps.accounts.urls")),
    path("api/", include("apps.roles.urls")),
    path("api/audit/", include("apps.audit.urls")),
    path("api/master/", include("apps.master.urls")),
    path("api/leads/", include("apps.leads.urls")),
    path("api/employees/", include("apps.employees.urls")),
    path("api/leaves/", include("apps.leaves.urls")),
    path("api/admissions/", include("apps.admissions.urls")),
    path("api/fees/", include("apps.fees.urls")),
    path("api/academics/", include("apps.academics.urls")),
    path("api/audit-reports/", include("apps.audit_reports.urls")),
    path("api/hr/relieving/", include("apps.relieving.urls")),
    path("api/courseware/", include("apps.courseware.urls")),
    path("api/student-leaves/", include("apps.student_leaves.urls")),
    path("api/student-documents/", include("apps.student_documents.urls")),
    path("api/appointments/", include("apps.appointments.urls")),
    path("api/portal/", include("apps.portal.urls")),
    path("api/common/", include("apps.common.urls")),
    path("api/tasks/", include("apps.tasks.urls")),
    path("api/notifications/", include("apps.notifications.urls")),
    path("api/payments/", include("apps.payments.urls")),
    # System Emails must be registered before the catch-all comms include.
    path("api/comms/system-emails/", include("apps.notifications.template_urls")),
    path("api/comms/", include("apps.communications.urls")),
]

if settings.ADMIN_SITE_ENABLED:
    urlpatterns.insert(1, path(settings.ADMIN_URL_PATH, admin.site.urls))

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
