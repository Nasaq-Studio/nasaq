from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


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
    # The last turn that was read to suggest notes. See suggestions.py.
    scanned_turn = models.PositiveBigIntegerField(default=0)

    def __str__(self):
        return self.name


class Fact(models.Model):
    """One note. Its text never changes: an edit retires it and adds another."""

    # Empty for a note that belongs to every project.
    project = models.ForeignKey(
        Project, null=True, on_delete=models.PROTECT, related_name="facts"
    )
    body = models.CharField(max_length=360)
    source = models.CharField(max_length=140)
    active = models.BooleanField(default=True)
    pinned = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["project", "body"],
                condition=Q(active=True),
                nulls_distinct=False,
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
    body = models.TextField(max_length=12_000)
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
    # The model's name when it answered. Empty when no model was involved.
    source = models.CharField(max_length=200, blank=True)
    # A turn answered on a private address is never sent to an outside provider.
    on_device = models.BooleanField(default=False)
    fallback = models.BooleanField(default=False)
    shared_notes = models.BooleanField(default=False)
    memory_version = models.PositiveIntegerField()
    brief = models.ForeignKey(Brief, null=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]
        indexes = [models.Index(fields=["project", "id"])]


class Provider(models.Model):
    """A model service configured by the owner. Money is in integer micro-USD."""

    class Kind(models.TextChoices):
        ANTHROPIC = "anthropic", "Anthropic API"
        OPENAI_COMPATIBLE = "openai_compatible", "OpenAI-compatible API"
        CLAUDE_CLI = "claude_cli", "اشتراك Claude Code"
        CODEX_CLI = "codex_cli", "اشتراك Codex"
        AZURE_SPEECH = "azure_speech", "Azure Speech"
        GEMINI_SPEECH = "gemini_speech", "Gemini Speech"

    SUBSCRIPTIONS = frozenset({Kind.CLAUDE_CLI, Kind.CODEX_CLI})
    WITH_ADDRESS = frozenset({Kind.OPENAI_COMPATIBLE, Kind.AZURE_SPEECH})

    name = models.CharField(max_length=60, unique=True)
    kind = models.CharField(max_length=20, choices=Kind)
    base_url = models.CharField(max_length=300, blank=True)
    sealed_key = models.TextField(blank=True, editable=False)
    key_hint = models.CharField(max_length=4, blank=True, editable=False)
    enabled = models.BooleanField(default=False)
    share_notes = models.BooleanField(default=False)
    monthly_limit = models.PositiveBigIntegerField(default=10_000_000)
    tested_at = models.DateTimeField(null=True)
    test_ok = models.BooleanField(null=True)
    test_error = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(kind__in=["openai_compatible", "azure_speech"]) & ~Q(base_url="")
                )
                | (~Q(kind__in=["openai_compatible", "azure_speech"]) & Q(base_url="")),
                name="address_only_for_some_kinds",
            ),
            models.CheckConstraint(
                condition=~Q(kind__in=["claude_cli", "codex_cli"]) | Q(sealed_key=""),
                name="subscriptions_hold_no_key",
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def is_subscription(self):
        return self.kind in self.SUBSCRIPTIONS

    @property
    def is_speech(self):
        """It reads text aloud. Its models are voices, priced per character."""
        return self.kind in (self.Kind.AZURE_SPEECH, self.Kind.GEMINI_SPEECH)

    @property
    def reads_whole(self):
        """It is sent a whole reply at once, because it allows few requests a day."""
        return self.kind == self.Kind.GEMINI_SPEECH


class ModelEntry(models.Model):
    provider = models.ForeignKey(
        Provider, on_delete=models.PROTECT, related_name="models"
    )
    identifier = models.CharField(max_length=120)
    label = models.CharField(max_length=80, blank=True)
    # Micro-USD per million tokens. Empty means the owner has not set a price.
    input_price = models.PositiveBigIntegerField(null=True)
    output_price = models.PositiveBigIntegerField(null=True)
    priced_at = models.DateTimeField(null=True)
    # Includes hidden reasoning, so a low limit can cut off a short answer.
    max_output = models.PositiveIntegerField(default=4096)
    enabled = models.BooleanField(default=False)

    class Meta:
        ordering = ["provider_id", "identifier"]
        constraints = [
            models.UniqueConstraint(
                fields=["provider", "identifier"], name="unique_provider_model"
            )
        ]

    def __str__(self):
        return self.label or self.identifier

    @property
    def title(self):
        return f"{self.provider} · {self}"


class Voice(models.Model):
    """The voice that reads one language. Without a model, the one on this device."""

    LANGUAGES = [("ar", "العربية"), ("en", "الإنجليزية")]

    language = models.CharField(max_length=2, choices=LANGUAGES, primary_key=True)
    entry = models.ForeignKey(
        ModelEntry, null=True, on_delete=models.PROTECT, related_name="+"
    )
    speed = models.SmallIntegerField(default=0)  # Percent faster or slower.

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(speed__gte=-50, speed__lte=50), name="voice_speed_in_range"
            )
        ]


class Purpose(models.TextChoices):
    CHAT = "chat", "المحادثة"
    DRAFT = "draft", "المسودات"


class Route(models.Model):
    """The owner's model choice for each use."""

    purpose = models.CharField(max_length=12, choices=Purpose, primary_key=True)
    primary = models.ForeignKey(ModelEntry, on_delete=models.PROTECT, related_name="+")
    fallback = models.ForeignKey(
        ModelEntry, null=True, on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(fallback=None) | ~Q(fallback=models.F("primary")),
                name="fallback_differs_from_primary",
            )
        ]


class Agent(models.Model):
    """A role that the owner wrote, and the model that performs it."""

    name = models.CharField(max_length=60, unique=True)
    # The orchestrator reads `summary` to choose. The agent reads `instructions`.
    summary = models.CharField(max_length=200)
    instructions = models.TextField(max_length=2000)
    primary = models.ForeignKey(
        ModelEntry, null=True, on_delete=models.PROTECT, related_name="+"
    )
    fallback = models.ForeignKey(
        ModelEntry, null=True, on_delete=models.PROTECT, related_name="+"
    )
    enabled = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(enabled=False) | Q(primary__isnull=False),
                name="enabled_agent_has_a_model",
            ),
            models.CheckConstraint(
                condition=Q(fallback=None)
                | (Q(primary__isnull=False) & ~Q(fallback=models.F("primary"))),
                name="agent_fallback_differs_from_primary",
            ),
        ]

    def __str__(self):
        return self.name


class Orchestrator(models.Model):
    """The one model that divides requests between agents, and its limits."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    primary = models.ForeignKey(
        ModelEntry, null=True, on_delete=models.PROTECT, related_name="+"
    )
    enabled = models.BooleanField(default=False)
    max_steps = models.PositiveSmallIntegerField(default=3)
    max_cost = models.PositiveBigIntegerField(default=500_000)  # For one request.

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(id=1), name="single_orchestrator"),
            models.CheckConstraint(
                condition=Q(enabled=False) | Q(primary__isnull=False),
                name="enabled_orchestrator_has_a_model",
            ),
            models.CheckConstraint(
                condition=Q(max_steps__gte=1, max_steps__lte=6),
                name="orchestrator_steps_in_range",
            ),
        ]


class Run(models.Model):
    """One request divided between agents. Its brief receives the final draft."""

    class State(models.TextChoices):
        ACTIVE = "active", "يعمل"
        DONE = "done", "اكتمل"
        FAILED = "failed", "توقف"
        CANCELLED = "cancelled", "أُلغي"

    project = models.ForeignKey(Project, on_delete=models.PROTECT, related_name="runs")
    brief = models.ForeignKey(Brief, on_delete=models.PROTECT, related_name="runs")
    state = models.CharField(max_length=12, choices=State, default=State.ACTIVE)
    memory_version = models.PositiveIntegerField()
    # Limits and access of the orchestrator when the run began. Every model that
    # takes part must have this access, because it reads what the others wrote.
    max_steps = models.PositiveSmallIntegerField()
    max_cost = models.PositiveBigIntegerField()
    on_device = models.BooleanField()
    notes_allowed = models.BooleanField()
    started_at = models.DateTimeField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["project"],
                condition=Q(state="active"),
                name="one_active_run_per_project",
            )
        ]


class Step(models.Model):
    """One call in a run, or two when the fallback was needed."""

    class Kind(models.TextChoices):
        PLAN = "plan", "التخطيط"
        WORK = "work", "مهمة"
        COMBINE = "combine", "تجميع النتائج"

    class State(models.TextChoices):
        PENDING = "pending", "في الانتظار"
        RUNNING = "running", "يعمل الآن"
        DONE = "done", "اكتمل"
        FAILED = "failed", "فشل"
        LOST = "lost", "ضاع الرد"

    run = models.ForeignKey(Run, on_delete=models.CASCADE, related_name="steps")
    position = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=12, choices=Kind)
    state = models.CharField(max_length=12, choices=State, default=State.PENDING)
    agent = models.ForeignKey(Agent, null=True, on_delete=models.PROTECT)
    task = models.TextField(blank=True)
    uses = models.JSONField(default=list)
    instructions = models.TextField(blank=True)
    result = models.TextField(blank=True)
    source = models.CharField(max_length=200, blank=True)
    fallback = models.BooleanField(default=False)
    error = models.CharField(max_length=20, blank=True)
    started_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(fields=["run", "position"], name="one_step_each"),
            models.CheckConstraint(
                condition=Q(kind="work", agent__isnull=False)
                | (~Q(kind="work") & Q(agent=None)),
                name="only_work_has_an_agent",
            ),
        ]


class Operator(models.Model):
    """The model that uses the browser, and what it knows about the owner."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    primary = models.ForeignKey(
        ModelEntry, null=True, on_delete=models.PROTECT, related_name="+"
    )
    enabled = models.BooleanField(default=False)
    about = models.TextField(max_length=3000, blank=True)
    max_moves = models.PositiveSmallIntegerField(default=60)  # For one mission.
    max_cost = models.PositiveBigIntegerField(default=1_000_000)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(id=1), name="single_operator"),
            models.CheckConstraint(
                condition=Q(enabled=False) | Q(primary__isnull=False),
                name="enabled_operator_is_complete",
            ),
        ]


class Source(models.Model):
    """Something that he signs in to with an account of his own."""

    username = models.CharField(max_length=150, blank=True)
    sealed_password = models.TextField(blank=True, editable=False)
    enabled = models.BooleanField(default=True)
    # How watching it goes. One that fails waits, and does not hold up the others.
    error = models.CharField(max_length=20, blank=True)
    fails = models.PositiveSmallIntegerField(default=0)  # In a row.
    retry_at = models.DateTimeField(null=True)

    class Meta:
        abstract = True


class Site(Source):
    """A website that the owner lets him work on."""

    name = models.CharField(max_length=60)
    address = models.CharField(max_length=200)  # Such as https://example.com
    login = models.CharField(max_length=200, default="/login/")
    hosts = models.JSONField(default=list)  # Others that its pages need.
    about = models.CharField(max_length=500, blank=True)  # What he does there.
    active = models.BooleanField(default=True)  # False after the owner removed it.
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["address"], condition=Q(active=True), name="one_active_site"
            )
        ]

    def __str__(self):
        return self.name


class Inbox(Source):
    """His own mailbox. He only reads it, to notice what the sites tell him."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    host = models.CharField(max_length=200)
    port = models.PositiveIntegerField(default=993)
    # The last message that was read, in this numbering of the mailbox.
    numbering = models.BigIntegerField(null=True)
    last = models.BigIntegerField(default=0)
    checked_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(id=1), name="single_inbox")]


class Lesson(models.Model):
    """What the owner taught while the browser was in use. Sent with every mission."""

    body = models.CharField(max_length=500)
    watching = models.BooleanField(default=False)  # About what to notice, not the work.
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]


class Permit(models.Model):
    """One kind of form that the owner lets him send without asking again."""

    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="permits")
    button = models.CharField(max_length=200)
    path = models.CharField(max_length=300)  # Where it is sent, with # for a number.
    per_day = models.PositiveSmallIntegerField(default=5)
    # What its numbers may be, by field: [least, most, unit], or the exact text.
    limits = models.JSONField(default=dict)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["site", "button", "path"],
                condition=Q(active=True),
                name="one_active_permit",
            )
        ]


class Routine(models.Model):
    """A goal that starts by itself at set times."""

    EVERY = [
        (1, "كل ساعة"),
        (3, "كل 3 ساعات"),
        (6, "كل 6 ساعات"),
        (12, "كل 12 ساعة"),
        (24, "كل يوم"),
        (168, "كل أسبوع"),
    ]

    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="routines")
    goal = models.TextField(max_length=1000)
    every = models.PositiveSmallIntegerField(choices=EVERY, default=24)
    next_at = models.DateTimeField()
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["next_at"]


class Mission(models.Model):
    """One goal to reach in the browser."""

    class State(models.TextChoices):
        QUEUED = "queued", "في الدور"
        ACTIVE = "active", "يعمل"
        WAITING = "waiting", "ينتظر ردك"
        DONE = "done", "اكتملت"
        FAILED = "failed", "توقفت"
        CANCELLED = "cancelled", "أُلغيت"

    OPEN = (State.ACTIVE, State.WAITING)

    class Origin(models.TextChoices):
        OWNER = "owner", "منك"
        EXPLORE = "explore", "استكشاف"
        WATCH = "watch", "من المتابعة"

    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="missions")
    goal = models.TextField(max_length=1000)
    origin = models.CharField(max_length=10, choices=Origin, default=Origin.OWNER)
    routine = models.ForeignKey(
        Routine, null=True, on_delete=models.PROTECT, related_name="missions"
    )
    state = models.CharField(max_length=12, choices=State, default=State.ACTIVE)
    error = models.CharField(max_length=20, blank=True)
    # A fault that may pass, such as no connection. He tries again by himself.
    tries = models.PositiveSmallIntegerField(default=0)  # In a row.
    retry_at = models.DateTimeField(null=True)
    summary = models.TextField(blank=True)
    max_moves = models.PositiveSmallIntegerField()
    max_cost = models.PositiveBigIntegerField()
    # The page as it was last seen.
    title = models.CharField(max_length=200, blank=True)
    image = models.BinaryField(null=True)
    image_number = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]
        constraints = [
            # There is one browser.
            models.UniqueConstraint(
                models.Value(1),
                condition=Q(state__in=["active", "waiting"]),
                name="one_open_mission",
            )
        ]


class Move(models.Model):
    """One thing that the model did, asked or proposed, and why."""

    class Kind(models.TextChoices):
        CLICK = "click", "ضغط"
        FILL = "fill", "كتابة"
        WRITE = "write", "تجهيز ملف"
        ATTACH = "attach", "إرفاق ملف"
        RUN = "run", "تشغيل ملف"
        BACK = "back", "رجوع"
        WATCH = "watch", "متابعة صفحة"
        ASK = "ask", "سؤال لك"
        CODE = "code", "كود الدخول"
        FINISH = "finish", "إنهاء"
        TOLD = "told", "توجيه منك"
        CONFUSED = "confused", "رد غير مفهوم"

    class State(models.TextChoices):
        WAITING = "waiting", "ينتظر ردك"
        APPROVED = "approved", "وافقت عليه"
        RUNNING = "running", "يُنفَّذ"
        DONE = "done", "تم"
        REFUSED = "refused", "رفضته"
        FAILED = "failed", "لم يتم"
        LOST = "lost", "غير مؤكد"

    mission = models.ForeignKey(Mission, on_delete=models.CASCADE, related_name="moves")
    kind = models.CharField(max_length=12, choices=Kind)
    state = models.CharField(max_length=12, choices=State, default=State.DONE)
    why = models.CharField(max_length=500, blank=True)
    # What it used: an element, the fields, or the form that waits for approval.
    detail = models.JSONField(default=dict)
    permit = models.ForeignKey(
        Permit, null=True, on_delete=models.PROTECT, related_name="moves"
    )
    reply = models.TextField(max_length=1000, blank=True)  # From the owner.
    error = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]


class Watcher(models.Model):
    """How he keeps an eye on the site, and how the last look went."""

    EVERY = [(1, "كل دقيقة"), (5, "كل 5 دقايق"), (15, "كل ربع ساعة"), (60, "كل ساعة")]

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    enabled = models.BooleanField(default=False)
    every = models.PositiveSmallIntegerField(choices=EVERY, default=1)  # Minutes.
    # Judges what changed. The model of the browser when empty.
    primary = models.ForeignKey(
        ModelEntry, null=True, on_delete=models.PROTECT, related_name="+"
    )
    next_at = models.DateTimeField(null=True)
    checked_at = models.DateTimeField(null=True)
    error = models.CharField(max_length=20, blank=True)
    fails = models.PositiveSmallIntegerField(default=0)  # In a row.

    class Meta:
        constraints = [models.CheckConstraint(condition=Q(id=1), name="single_watcher")]


class Watch(models.Model):
    """One page that he looks at again and again."""

    class State(models.TextChoices):
        SUGGESTED = "suggested", "مقترحة"
        ACTIVE = "active", "بيتابعها"
        ENDED = "ended", "انتهت"

    site = models.ForeignKey(Site, on_delete=models.PROTECT, related_name="watches")
    name = models.CharField(max_length=100)
    address = models.CharField(max_length=300)  # Within the site.
    until = models.CharField(max_length=200, blank=True)  # When he may stop by himself.
    mission = models.ForeignKey(  # The one in which he chose it. None for the owner's.
        Mission, null=True, on_delete=models.SET_NULL, related_name="watches"
    )
    state = models.CharField(max_length=10, choices=State, default=State.ACTIVE)
    # Fingerprints of the lines, never their text. None before the first look.
    seen = models.JSONField(null=True)
    noise = models.JSONField(default=list)  # Lines that change by themselves.
    checked_at = models.DateTimeField(null=True)
    changed_at = models.DateTimeField(null=True)
    error = models.CharField(max_length=20, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["site", "address"],
                condition=~Q(state="ended"),
                name="one_watch_for_a_page",
            )
        ]


class Notice(models.Model):
    """What he noticed, and what he decided about it."""

    class Kind(models.TextChoices):
        IGNORED = "ignored", "اتجاهله"
        TOLD = "told", "بلّغك بيه"
        ACTED = "acted", "بدأ فيه"
        PROBLEM = "problem", "مشكلة"

    FOR_OWNER = (Kind.TOLD, Kind.PROBLEM)

    site = models.ForeignKey(  # None for a message that belongs to no site.
        Site, null=True, on_delete=models.PROTECT, related_name="+"
    )
    kind = models.CharField(max_length=10, choices=Kind)
    text = models.CharField(max_length=300)
    pages = models.CharField(max_length=300, blank=True)
    mission = models.ForeignKey(
        Mission, null=True, on_delete=models.SET_NULL, related_name="notices"
    )
    read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]


class File(models.Model):
    """One version of a file that he made, or that came from the site. Never edited."""

    mission = models.ForeignKey(Mission, on_delete=models.CASCADE, related_name="files")
    name = models.CharField(max_length=100)
    made = models.BooleanField()  # By him. Otherwise it came from the site.
    body = models.BinaryField()
    digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]

    @property
    def text(self):
        """The content if it can be read as text, or nothing."""
        try:
            text = bytes(self.body).decode()
        except UnicodeDecodeError:
            return None
        return None if "\0" in text else text


class Call(models.Model):
    """Usage of one provider request. Never stores prompts or replies."""

    class State(models.TextChoices):
        RESERVED = "reserved", "قيد التنفيذ"
        DONE = "done", "اكتمل"
        FAILED = "failed", "فشل"
        LOST = "lost", "ضاع الرد"

    class Billing(models.TextChoices):
        API = "api", "API"
        SUBSCRIPTION = "subscription", "اشتراك"
        LOCAL = "local", "محلي"

    PURPOSES = [
        *Purpose.choices,
        ("test", "اختبار الاتصال"),
        ("agent", "مهمة Agent"),
        ("plan", "الـ Orchestrator"),
        ("combine", "تجميع النتائج"),
        ("suggest", "اقتراح الملاحظات"),
        ("speak", "نطق الردود"),
        ("browse", "استخدام المتصفح"),
        ("review", "مراجعة التسليم"),
        ("watch", "متابعة الموقع"),
        ("look", "رسم الشكل"),
    ]

    model = models.ForeignKey(
        ModelEntry, on_delete=models.PROTECT, related_name="calls"
    )
    step = models.ForeignKey(
        Step, null=True, on_delete=models.PROTECT, related_name="calls"
    )
    mission = models.ForeignKey(
        Mission, null=True, on_delete=models.PROTECT, related_name="calls"
    )
    purpose = models.CharField(max_length=12, choices=PURPOSES)
    state = models.CharField(max_length=12, choices=State, default=State.RESERVED)
    billing = models.CharField(max_length=12, choices=Billing)
    error = models.CharField(max_length=20, blank=True)
    # For a voice, the characters that it was sent.
    input_tokens = models.PositiveIntegerField(null=True)
    output_tokens = models.PositiveIntegerField(null=True)
    reserved_cost = models.PositiveBigIntegerField(default=0)
    cost = models.PositiveBigIntegerField(null=True)
    duration_ms = models.PositiveIntegerField(null=True)
    provider_request_id = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]
        indexes = [models.Index(fields=["model", "created_at"])]


class Suggester(models.Model):
    """The one model that suggests notes, and how its last reading went."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    primary = models.ForeignKey(
        ModelEntry, null=True, on_delete=models.PROTECT, related_name="+"
    )
    enabled = models.BooleanField(default=False)
    read_at = models.DateTimeField(null=True)
    retry_at = models.DateTimeField(null=True)
    error = models.CharField(max_length=20, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(id=1), name="single_suggester"),
            models.CheckConstraint(
                condition=Q(enabled=False) | Q(primary__isnull=False),
                name="enabled_suggester_has_a_model",
            ),
        ]


class Suggestion(models.Model):
    """A possible note. Models never receive it unless the owner saves it."""

    class State(models.TextChoices):
        WAITING = "waiting", "بانتظار المراجعة"
        SAVED = "saved", "محفوظ"
        IGNORED = "ignored", "متجاهَل"

    project = models.ForeignKey(
        Project, on_delete=models.CASCADE, related_name="suggestions"
    )
    turn = models.ForeignKey(Turn, on_delete=models.CASCADE, related_name="+")
    body = models.CharField(max_length=360)
    state = models.CharField(max_length=12, choices=State, default=State.WAITING)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["pk"]
        indexes = [models.Index(fields=["project", "state"])]

    @property
    def source(self):
        return f"رسالتك يوم {timezone.localdate(self.turn.created_at)}"


class Look(models.Model):
    """One appearance: a ready figure, or one painted from the owner's photo.

    The worker asks the model for two pictures. The owner's browser then fits them to
    the 3D figure and sends back the result, and the photos are deleted.
    """

    class State(models.TextChoices):
        DRAWING = "drawing", "بيترسم"
        FITTING = "fitting", "بيتركب على المجسم"
        READY = "ready", "جاهز"
        FAILED = "failed", "ماكملش"

    base = models.CharField(max_length=40)
    entry = models.ForeignKey(
        ModelEntry, null=True, on_delete=models.PROTECT, related_name="+"
    )
    state = models.CharField(max_length=12, choices=State, default=State.DRAWING)
    error = models.CharField(max_length=20, blank=True)
    active = models.BooleanField(default=False)
    photo = models.BinaryField(null=True)
    close = models.BinaryField(null=True)  # The same photo, cut around the face.
    head = models.BinaryField(null=True)
    body = models.BinaryField(null=True)
    shape = models.BinaryField(null=True)  # How far each point of the figure moves.
    portrait = models.BinaryField(null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["active"], condition=Q(active=True), name="one_active_look"
            ),
            models.CheckConstraint(
                condition=Q(active=False) | Q(state="ready"),
                name="active_look_is_ready",
            ),
        ]


class Persona(models.Model):
    """One published version of who the digital human is. Rows are never edited."""

    name_ar = models.CharField(max_length=40)
    name_en = models.CharField(max_length=40)
    specialty = models.CharField(max_length=300)
    style = models.TextField(max_length=600)
    guidance = models.TextField(max_length=1500, blank=True)
    greeting_ar = models.CharField(max_length=300)
    greeting_en = models.CharField(max_length=300)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]

    def __str__(self):
        return self.name_ar

    @property
    def version(self):
        return f"persona-{self.pk or 0}"

    @property
    def disclosure(self):
        """Written here, so that no persona can remove it."""
        return f"أنا {self.name_ar}، نظام ذكاء اصطناعي يعمل بإشراف بشري."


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
        PROVIDER_ADDED = "provider_added", "إضافة بروفايدر"
        PROVIDER_CHANGED = "provider_changed", "تعديل بروفايدر"
        PROVIDER_KEY = "provider_key", "تغيير مفتاح بروفايدر"
        PROVIDER_ON = "provider_on", "تفعيل بروفايدر"
        PROVIDER_OFF = "provider_off", "تعطيل بروفايدر"
        MODEL_CHANGED = "model_changed", "تعديل موديل"
        ROUTE_CHANGED = "route_changed", "تغيير الموديل المستخدم"
        AGENT_ADDED = "agent_added", "إضافة Agent"
        AGENT_CHANGED = "agent_changed", "تعديل Agent"
        AGENT_ON = "agent_on", "تفعيل Agent"
        AGENT_OFF = "agent_off", "تعطيل Agent"
        DELEGATED = "delegated", "توزيع الطلب على الفريق"
        CONTINUED = "continued", "استكمال عمل الفريق"
        CANCELLED = "cancelled", "إلغاء عمل الفريق"
        ORCHESTRATOR_CHANGED = "orchestrator_changed", "تعديل الـ Orchestrator"
        PERSONA_PUBLISHED = "persona_published", "نشر شخصية"
        SUGGESTER_CHANGED = "suggester_changed", "تعديل اقتراح الملاحظات"
        VOICE_CHANGED = "voice_changed", "تغيير الصوت"
        OPERATOR_CHANGED = "operator_changed", "تعديل إعدادات المتصفح"
        MISSION_STARTED = "mission_started", "بدء مهمة في المتصفح"
        MOVE_APPROVED = "move_approved", "موافقة على إرسال من المتصفح"
        MOVE_REFUSED = "move_refused", "رفض إرسال من المتصفح"
        MOVE_PERMITTED = "move_permitted", "إرسال من المتصفح بإذن سابق"
        PERMIT_ADDED = "permit_added", "السماح بإرسال دون سؤال"
        PERMIT_REMOVED = "permit_removed", "إلغاء الإرسال دون سؤال"
        ROUTINE_ADDED = "routine_added", "إضافة موعد"
        ROUTINE_REMOVED = "routine_removed", "إلغاء موعد"
        WATCH_CHANGED = "watch_changed", "تعديل المتابعة"
        SITE_CHANGED = "site_changed", "تعديل موقع وحسابه"
        INBOX_CHANGED = "inbox_changed", "تعديل الإيميل"
        LOOK_ASKED = "look_asked", "طلب شكل من صورة"
        LOOK_WORN = "look_worn", "تغيير الشكل"
        LOOK_REMOVED = "look_removed", "حذف شكل وصورته"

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
    provider = models.ForeignKey(Provider, null=True, on_delete=models.PROTECT)
    agent = models.ForeignKey(Agent, null=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-pk"]
