from django.conf import settings
from django.db import models
from django.db.models import Q


class Runtime(models.Model):
    """One shared gate for the single digital identity and its local worker."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    paused = models.BooleanField(default=False)
    heartbeat = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(id=1), name="single_runtime")]


class Project(models.Model):
    name = models.CharField(max_length=100, unique=True)
    memory_version = models.PositiveIntegerField(default=0)
    # Chat recorded before this memory version may repeat a retired fact.
    context_version = models.PositiveIntegerField(default=0)

    def __str__(self):
        return self.name


class Fact(models.Model):
    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="facts")
    body = models.CharField(max_length=360)
    source = models.CharField(max_length=140)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["project", "body"],
                condition=Q(active=True),
                name="unique_live_fact",
            )
        ]


class Brief(models.Model):
    class State(models.TextChoices):
        QUEUED = "queued", "قيد الانتظار"
        REVIEW = "review", "بانتظار المراجعة"
        ACCEPTED = "accepted", "معتمدة داخليًا"
        REJECTED = "rejected", "مرفوضة"
        FAILED = "failed", "تحتاج تدخّلًا"

    class Service(models.TextChoices):
        DOCS = "docs", "توثيق البرمجيات"
        TESTS = "tests", "اختبارات القبول"

    project = models.ForeignKey(
        Project, on_delete=models.PROTECT, related_name="briefs"
    )
    reference = models.CharField(max_length=100)
    service = models.CharField(max_length=12, choices=Service)
    body = models.TextField(max_length=4000)
    state = models.CharField(max_length=12, choices=State, default=State.QUEUED)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["project", "reference"], name="one_source_per_project"
            ),
        ]
        indexes = [models.Index(fields=["state", "id"])]


class Draft(models.Model):
    brief = models.ForeignKey(Brief, on_delete=models.PROTECT, related_name="drafts")
    identity_version = models.CharField(max_length=32)
    disclosure = models.CharField(max_length=240)
    memory_version = models.PositiveIntegerField()
    body = models.TextField(max_length=6000)
    evidence = models.ManyToManyField(Fact, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]


class Turn(models.Model):
    """Only completed exchanges are added to a project's conversation."""

    project = models.ForeignKey(Project, related_name="turns", on_delete=models.CASCADE)
    request_id = models.UUIDField(unique=True)
    prompt = models.CharField(max_length=1200)
    reply = models.TextField()
    language = models.CharField(max_length=2)
    kind = models.CharField(max_length=20)
    provider = models.CharField(max_length=16, default="qwen")
    shared_notes = models.BooleanField(default=False)
    memory_version = models.PositiveIntegerField()
    brief = models.ForeignKey(Brief, null=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]
        indexes = [models.Index(fields=["project", "id"])]


class Event(models.Model):
    class Kind(models.TextChoices):
        CREATED = "created", "إضافة مشروع"
        LEARNED = "learned", "توثيق معلومة"
        RETIRED = "retired", "استبعاد معلومة"
        RECEIVED = "received", "استلام طلب"
        DRAFTED = "drafted", "إنشاء مسودة"
        EDITED = "edited", "حفظ تعديل"
        ACCEPTED = "accepted", "اعتماد داخلي"
        REJECTED = "rejected", "رفض المسودة"
        REFRESH = "refresh", "طلب إعادة الإعداد"
        FAILED = "failed", "توقف إعداد الطلب"
        PAUSED = "paused", "إيقاف العامل مؤقتًا"
        RESUMED = "resumed", "استئناف العامل"

    kind = models.CharField(max_length=20, choices=Kind)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT
    )
    project = models.ForeignKey(Project, null=True, on_delete=models.PROTECT)
    brief = models.ForeignKey(
        Brief, null=True, on_delete=models.PROTECT, related_name="events"
    )
    draft = models.ForeignKey(Draft, null=True, on_delete=models.PROTECT)
    fact = models.ForeignKey(Fact, null=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]
