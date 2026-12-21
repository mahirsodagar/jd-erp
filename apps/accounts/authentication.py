from auditlog.context import auditlog_value
from rest_framework_simplejwt.authentication import JWTAuthentication


class AuditedJWTAuthentication(JWTAuthentication):
    """JWT login that also names the user in the data-change log.

    `AuditlogMiddleware` reads `request.user` before the view runs, but a
    JWT is only checked inside the DRF view, so every logged change used
    to be saved with no actor. The middleware's context for this request
    is open by now; fill the actor in.
    """

    def authenticate(self, request):
        result = super().authenticate(request)
        if result is not None:
            context = auditlog_value.get(None)
            if context is not None:
                context["actor"] = result[0]
        return result
