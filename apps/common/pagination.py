"""Shared pagination class + APIView mixin.

DRF's APIView doesn't auto-paginate; only Generic/List views do. The
existing list endpoints all subclass APIView, so this mixin gives them
a tiny `paginate(qs, serializer_cls)` helper without a wholesale
rewrite.
"""

from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response


class StandardPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = "page_size"
    max_page_size = 200


class PaginatedAPIViewMixin:
    """Drop-in helper. Usage:

        class MyView(PaginatedAPIViewMixin, APIView):
            def get(self, request):
                qs = Thing.objects.all()
                return self.paginate(qs, ThingSerializer)
    """

    pagination_class = StandardPagination

    def paginate(self, queryset, serializer_class, *,
                 serializer_context=None, **serializer_kwargs):
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(queryset, self.request, view=self)
        ctx = serializer_context or {"request": self.request}
        if page is not None:
            data = serializer_class(page, many=True, context=ctx,
                                     **serializer_kwargs).data
            return paginator.get_paginated_response(data)
        data = serializer_class(queryset, many=True, context=ctx,
                                 **serializer_kwargs).data
        return Response(data)


class ClampedPagination(StandardPagination):
    """A page past the end returns the LAST page instead of a 404, so
    deleting (or approving) the only row on the last page doesn't leave
    the screen on an error."""

    page_size = 10

    def get_page_number(self, request, paginator):
        number = super().get_page_number(request, paginator)
        try:
            return min(int(number), paginator.num_pages)
        except (TypeError, ValueError):
            return number  # "last", or junk DRF rejects itself


def paged_rows(request, queryset, to_rows, *, view=None, extra=None):
    """One `?page=` of `queryset` in the `{count, next, previous, results}`
    envelope; `to_rows` turns the page's objects into JSON rows. `extra` is
    a callable returning more envelope keys."""
    # Dates tie all the time; without a unique last key the database may
    # show a row on two pages and skip another.
    ordering = queryset.query.order_by or queryset.model._meta.ordering
    queryset = queryset.order_by(*ordering, "-pk")
    paginator = ClampedPagination()
    page = paginator.paginate_queryset(queryset, request, view=view)
    response = paginator.get_paginated_response(to_rows(page))
    if extra is not None:
        response.data.update(extra())
    return response


def paged_or_capped(request, queryset, serializer_class, *, cap, view=None,
                    context=None, extra=None):
    """`?page=` opts into the `{count, next, previous, results}` envelope,
    which reaches every row. Without it the plain list capped at `cap`
    (None = no cap) stays, for the callers that still read the whole set
    (calendar, dashboard, portal...).

    `extra` is a callable returning more envelope keys (e.g. averages over
    the whole filtered set); it only runs for a paged request.
    """
    context = context or {"request": request}
    if not request.query_params.get("page"):
        return Response(serializer_class(
            queryset[:cap], many=True, context=context).data)
    return paged_rows(
        request, queryset,
        lambda page: serializer_class(page, many=True, context=context).data,
        view=view, extra=extra)
