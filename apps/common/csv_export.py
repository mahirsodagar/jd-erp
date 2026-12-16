"""Server-rendered CSV downloads for list/report endpoints.

Mirrors the legacy JD_ERP exports: one header row then data rows, the
file named after the report (e.g. "Student Data.csv"). A UTF-8 BOM is
written first so Excel shows ₹ and non-ASCII names correctly.

Endpoints opt in with `?output=csv`; see `wants_csv`.
"""

import csv
from datetime import date, datetime

from django.http import HttpResponse, StreamingHttpResponse
from django.utils import timezone

from apps.common.filenames import content_disposition


def wants_csv(request) -> bool:
    return (request.query_params.get("output") or "").lower() == "csv"


def fmt_date(value) -> str:
    """dd-mm-YYYY in local time; '' for None."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        value = timezone.localtime(value) if timezone.is_aware(value) else value
    if isinstance(value, (date, datetime)):
        return value.strftime("%d-%m-%Y")
    return str(value)


def csv_response(filename: str, header, rows) -> HttpResponse:
    """`rows` may be any iterable (a generator over `qs.iterator()` is fine)."""
    resp = HttpResponse(content_type="text/csv; charset=utf-8")
    # Same scheme as every other download: spaces → "_", unsafe chars dropped.
    resp["Content-Disposition"] = content_disposition([filename], ".csv")
    resp.write("﻿")
    w = csv.writer(resp)
    w.writerow(header)
    w.writerows(rows)
    return resp


class _Echo:
    def write(self, value):
        return value


def stream_csv_response(filename: str, header, rows) -> StreamingHttpResponse:
    """Same file as `csv_response`, sent as it is built. For exports large
    enough that the proxy would time out waiting for the whole file."""
    w = csv.writer(_Echo())

    def lines():
        yield "\ufeff" + w.writerow(header)
        for row in rows:
            yield w.writerow(row)

    resp = StreamingHttpResponse(
        lines(), content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = content_disposition([filename], ".csv")
    return resp
