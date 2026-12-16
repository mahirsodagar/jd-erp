"""Staff-side courseware CRUD. Student-side reads live in apps/portal."""

from django.http import Http404
from rest_framework import status as http
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.common.pagination import paged_or_capped
from apps.master.models import Batch, Subject

from . import services
from .files import validate_attachment
from .models import CoursewareAttachment, CoursewareTopic
from .permissions import has_perm
from .serializers import (
    CoursewareAttachmentSerializer, CoursewareTopicSerializer,
    PublishTopicSerializer,
)


def _can(user, action) -> bool:
    """action is one of: view, add, edit, delete."""
    return user.is_superuser or has_perm(user, f"courseware.{action}")


class CoursewareTopicListCreateView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def get(self, request):
        if not _can(request.user, "view"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        qs = (CoursewareTopic.objects
              .select_related("subject", "batch")
              .prefetch_related("attachments"))
        p = request.query_params
        # Academic year / campus / program come through the batch;
        # semester through the subject. Each is optional.
        if v := p.get("academic_year"):
            qs = qs.filter(batch__academic_year_id=v)
        if v := p.get("campus"):
            qs = qs.filter(batch__campus_id=v)
        if v := p.get("program"):
            qs = qs.filter(batch__program_id=v)
        if v := p.get("semester"):
            qs = qs.filter(subject__semester_id=v)
        if v := p.get("subject"):
            qs = qs.filter(subject_id=v)
        if v := p.get("batch"):
            qs = qs.filter(batch_id=v)
        return paged_or_capped(request, qs, CoursewareTopicSerializer,
                               cap=None, view=self)

    def post(self, request):
        if not _can(request.user, "add"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        s = PublishTopicSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        try:
            subject = Subject.objects.get(pk=d["subject"])
            batch = Batch.objects.get(pk=d["batch"])
        except (Subject.DoesNotExist, Batch.DoesNotExist):
            return Response({"detail": "Subject or batch not found."},
                            status=http.HTTP_400_BAD_REQUEST)
        files = d.get("attachments", [])
        names = d.get("attachment_names", [])
        attachments = [
            {"name": names[i] if i < len(names) else f.name, "file": f}
            for i, f in enumerate(files)
        ]
        topic = services.publish_topic(
            subject=subject, batch=batch,
            name=d["name"], description=d.get("description", ""),
            image=d.get("image"),
            attachments=attachments, created_by=request.user,
        )
        return Response(
            CoursewareTopicSerializer(topic, context={"request": request}).data,
            status=http.HTTP_201_CREATED,
        )


class CoursewareTopicDetailView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def get(self, request, pk):
        if not _can(request.user, "view"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            topic = (CoursewareTopic.objects
                     .select_related("subject", "batch")
                     .prefetch_related("attachments")
                     .get(pk=pk))
        except CoursewareTopic.DoesNotExist as e:
            raise Http404 from e
        return Response(CoursewareTopicSerializer(
            topic, context={"request": request},
        ).data)

    def patch(self, request, pk):
        if not _can(request.user, "edit"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            topic = CoursewareTopic.objects.get(pk=pk)
        except CoursewareTopic.DoesNotExist as e:
            raise Http404 from e
        for f in ("name", "description", "is_published"):
            if f in request.data:
                setattr(topic, f, request.data[f])
        topic.save()
        return Response(CoursewareTopicSerializer(
            topic, context={"request": request},
        ).data)

    def delete(self, request, pk):
        if not _can(request.user, "delete"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            topic = CoursewareTopic.objects.get(pk=pk)
        except CoursewareTopic.DoesNotExist as e:
            raise Http404 from e
        topic.delete()
        return Response(status=http.HTTP_204_NO_CONTENT)


class CoursewareTopicCopyView(APIView):
    """POST `{"batch": <id>}` — copy this topic (name, description, cover
    image, attachments, published state) to another active batch of
    the same program, mapping that batch's students. Needs
    `courseware.add`, the same key as publishing a topic."""
    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not _can(request.user, "add"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            topic = (CoursewareTopic.objects
                     .select_related("batch").get(pk=pk))
        except CoursewareTopic.DoesNotExist as e:
            raise Http404 from e
        try:
            batch = Batch.objects.get(pk=request.data.get("batch"))
        except (Batch.DoesNotExist, ValueError, TypeError):
            return Response({"batch": "Batch not found."},
                            status=http.HTTP_400_BAD_REQUEST)
        if not batch.is_active:
            return Response({"batch": "Batch is inactive."},
                            status=http.HTTP_400_BAD_REQUEST)
        if batch.pk == topic.batch_id:
            return Response({"batch": "Already published to this batch."},
                            status=http.HTTP_400_BAD_REQUEST)
        if batch.program_id != topic.batch.program_id:
            return Response(
                {"batch": "Batch must belong to the same program."},
                status=http.HTTP_400_BAD_REQUEST)
        if CoursewareTopic.objects.filter(
                batch=batch, subject_id=topic.subject_id, name=topic.name,
        ).exists():
            return Response(
                {"batch": "This batch already has a topic with the same "
                          "name for this subject."},
                status=http.HTTP_400_BAD_REQUEST)
        copy = services.copy_topic_to_batch(
            topic=topic, batch=batch, created_by=request.user)
        copy = (CoursewareTopic.objects
                .select_related("subject", "batch")
                .prefetch_related("attachments").get(pk=copy.pk))
        return Response(
            CoursewareTopicSerializer(copy, context={"request": request}).data,
            status=http.HTTP_201_CREATED,
        )


class CoursewareAttachmentAddView(APIView):
    permission_classes = [IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, pk):
        if not _can(request.user, "add"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            topic = CoursewareTopic.objects.get(pk=pk)
        except CoursewareTopic.DoesNotExist as e:
            raise Http404 from e
        file = request.FILES.get("file")
        if not file:
            return Response({"file": "Required."},
                            status=http.HTTP_400_BAD_REQUEST)
        try:
            validate_attachment(file)  # PDF / image / video only
        except ValidationError as e:
            return Response({"file": e.detail}, status=http.HTTP_400_BAD_REQUEST)
        att = CoursewareAttachment.objects.create(
            topic=topic, name=request.data.get("name", file.name),
            file=file, uploaded_by=request.user,
        )
        return Response(
            CoursewareAttachmentSerializer(att, context={"request": request}).data,
            status=http.HTTP_201_CREATED,
        )


class CoursewareAttachmentDeleteView(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, pk):
        if not _can(request.user, "delete"):
            return Response({"detail": "Permission denied."},
                            status=http.HTTP_403_FORBIDDEN)
        try:
            att = CoursewareAttachment.objects.get(pk=pk)
        except CoursewareAttachment.DoesNotExist as e:
            raise Http404 from e
        att.delete()
        return Response(status=http.HTTP_204_NO_CONTENT)
