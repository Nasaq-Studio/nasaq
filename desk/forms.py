import unicodedata

from django import forms

from . import sites
from .models import (
    Brief,
    Fact,
    ModelEntry,
    Persona,
    Project,
    Routine,
    Site,
    Watcher,
)


class ProjectForm(forms.Form):
    name = forms.CharField(label="اسم المشروع", max_length=100)


class BriefForm(forms.Form):
    project = forms.ModelChoiceField(
        label="المشروع",
        queryset=Project.objects.order_by("name"),
        empty_label="اختر مشروعًا",
    )
    reference = forms.CharField(
        label="مرجع الطلب",
        max_length=100,
        help_text="استخدم معرّف المصدر نفسه في كل مرة لمنع تكرار الطلب.",
    )
    service = forms.ChoiceField(label="الخدمة", choices=Brief.Service.choices)
    body = forms.CharField(
        label="نص الطلب",
        max_length=4000,
        widget=forms.Textarea(attrs={"rows": 6, "placeholder": "ما المطلوب تسليمه؟"}),
    )


class FactForm(forms.ModelForm):
    class Meta:
        model = Fact
        fields = ("body", "source")
        labels = {"body": "الملاحظة", "source": "المصدر"}
        widgets = {"body": forms.Textarea(attrs={"rows": 3})}


class ReviewForm(forms.Form):
    draft_id = forms.IntegerField(required=False, min_value=1)
    action = forms.ChoiceField(
        choices=[(v, v) for v in ("edit", "accept", "reject", "refresh")]
    )
    text = forms.CharField(required=False, max_length=12_000)


MICRO = 1_000_000


def to_usd(micro):
    """Plain digits: 3000000 -> '3', 100000 -> '0.1'."""
    if micro is None:
        return ""
    text = f"{micro // MICRO}.{micro % MICRO:06d}"
    return text.rstrip("0").rstrip(".")


class UsdField(forms.DecimalField):
    """Edited in dollars, stored as integer micro-USD."""

    def __init__(self, *, places=6, **kwargs):
        super().__init__(
            min_value=0, max_value=1_000_000, decimal_places=places, **kwargs
        )

    def clean(self, value):
        value = super().clean(value)
        return None if value is None else int(value * MICRO)


def key_field(**kwargs):
    # A password input never renders the submitted value back into the page.
    return forms.CharField(
        max_length=600,
        widget=forms.PasswordInput(
            attrs={"autocomplete": "new-password", "dir": "ltr"}
        ),
        **kwargs,
    )


class KeyForm(forms.Form):
    key = key_field(label="المفتاح الجديد")


class ProviderForm(forms.Form):
    name = forms.CharField(label="الاسم", max_length=60)
    base_url = forms.CharField(
        label="عنوان الـ API",
        max_length=300,
        widget=forms.TextInput(attrs={"dir": "ltr", "inputmode": "url"}),
        help_text="مثل https://api.openai.com/v1. لبرنامج على جهازك مثل Ollama "
        "استخدم http://host.docker.internal:11434/v1 وليس localhost.",
    )
    monthly_limit = UsdField(
        places=2,
        label="حد الصرف الشهري بالدولار",
        help_text="يتوقف النداء قبل إرساله إذا كانت تكلفته القصوى قد تتجاوز الحد. "
        "يبدأ العد من جديد أول كل شهر. الصفر يوقف كل نداء له سعر.",
    )
    share_notes = forms.BooleanField(
        label="السماح بإرسال ملاحظات المشاريع إليه",
        required=False,
        help_text="عند التفعيل تصل إليه ملاحظات المشروع والملاحظات العامة مع كل رسالة، حتى 16 كيلوبايت.",
    )

    def __init__(self, *args, kind, subscription=False, **kwargs):
        super().__init__(*args, **kwargs)
        if kind == "azure_speech":
            region = self.fields["base_url"]
            region.label = "المنطقة"
            region.help_text = "مثل westeurope. تجدها بجانب المفتاح في صفحة Keys and Endpoint في Azure."
        elif kind != "openai_compatible":
            del self.fields["base_url"]
        if kind.endswith("_speech"):
            notes = self.fields["share_notes"]
            notes.label = "السماح بنطق الردود التي قد تحتوي على ملاحظات"
            notes.help_text = "دون ذلك ينطق هذه الردود الصوت المحلي. ردود الموديل المحلي لا تُرسل أبدًا."
        if kind == "gemini_speech":
            notes.help_text += (
                " في الاستخدام المجاني تستخدم جوجل النصوص لتحسين منتجاتها."
            )
        if subscription:  # Paid by the plan, not per call.
            del self.fields["monthly_limit"]


class NewProviderForm(ProviderForm):
    key = key_field(
        label="مفتاح الـ API",
        required=False,
        help_text="يُحفظ مشفرًا ولا يظهر مرة أخرى. يمكنك إضافته لاحقًا.",
    )
    field_order = ["name", "base_url", "key", "monthly_limit", "share_notes"]

    def __init__(self, *args, kind, **kwargs):
        names = {
            "anthropic": "Anthropic",
            "claude_cli": "اشتراك Claude",
            "codex_cli": "اشتراك ChatGPT",
            "azure_speech": "Azure Speech",
            "gemini_speech": "Gemini",
        }
        subscription = kind.endswith("_cli")
        super().__init__(
            *args,
            kind=kind,
            subscription=subscription,
            initial={"monthly_limit": "10", "name": names.get(kind, "")},
            **kwargs,
        )
        if subscription:
            del self.fields["key"]


class NewModelForm(forms.Form):
    identifier = forms.RegexField(
        r"\A[!-~]+\Z",
        label="معرّف الموديل",
        max_length=120,
        widget=forms.TextInput(attrs={"dir": "ltr", "placeholder": "claude-opus-5-6"}),
        error_messages={"invalid": "اكتب المعرّف كما يحدده البروفايدر، دون مسافات."},
    )

    def __init__(self, *args, names=None, speech=False, **kwargs):
        super().__init__(*args, **kwargs)
        if speech:
            self.fields["identifier"] = forms.RegexField(
                r"\A(ar|en)-[A-Za-z]{2}-[A-Za-z0-9:-]+\Z",
                label="معرّف الصوت",
                max_length=120,
                widget=forms.TextInput(
                    attrs={"dir": "ltr", "placeholder": "ar-EG-SalmaNeural"}
                ),
                error_messages={"invalid": "اكتب معرّف صوت عربي أو إنجليزي."},
            )
        if names:
            self.fields["identifier"].widget = forms.Select(
                attrs={"dir": "ltr"}, choices=[(name, name) for name in names]
            )


class ModelForm(forms.Form):
    label = forms.CharField(label="اسم العرض", max_length=80, required=False)
    input_price = UsdField(
        label="سعر الإدخال لكل مليون رمز بالدولار",
        required=False,
        help_text="من صفحة أسعار البروفايدر. دون سعر الإدخال والإخراج لا يعمل حد الصرف.",
    )
    output_price = UsdField(label="سعر الإخراج لكل مليون رمز بالدولار", required=False)
    max_output = forms.IntegerField(
        label="أقصى عدد رموز للرد",
        min_value=16,
        max_value=128_000,
        help_text="يشمل تفكير الموديل غير الظاهر. الرقم القليل قد يقطع الرد.",
    )
    enabled = forms.BooleanField(label="الموديل مفعّل", required=False)

    def __init__(self, *args, subscription=False, speech=False, **kwargs):
        super().__init__(*args, **kwargs)
        if speech:
            del self.fields["output_price"], self.fields["max_output"]
            price = self.fields["input_price"]
            price.label = "السعر لكل مليون حرف بالدولار"
            price.help_text = "من صفحة أسعار البروفايدر. دون سعر لا يعمل حد الصرف. سعر Gemini تقديري، واكتب صفر لو حسابك مجاني."
            self.fields["enabled"].label = "الصوت مفعّل"
        if subscription:  # The programs accept neither a price nor an output limit.
            for name in ("input_price", "output_price", "max_output"):
                del self.fields[name]


class ModelChoice(forms.ModelChoiceField):
    def label_from_instance(self, entry):
        return entry.title


def model_rows(entries, *current):
    """Usable models, plus current choices so that saving never drops them."""
    ids = [entry.pk for entry in entries] + [entry.pk for entry in current if entry]
    return ModelEntry.objects.select_related("provider").filter(pk__in=ids)


class AgentForm(forms.Form):
    name = forms.CharField(label="الاسم", max_length=60)
    summary = forms.CharField(
        label="متى يُستخدم",
        max_length=200,
        help_text="يقرؤه الـ Orchestrator ليختار المناسب. مثل: يكتب الأدلة والتوثيق.",
    )
    instructions = forms.CharField(
        label="التعليمات",
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 6}),
        help_text="يقرؤها الـ Agent مع كل مهمة. تصل إلى البروفايدر، فلا تكتب فيها أسرارًا.",
    )
    primary = ModelChoice(
        None, label="الموديل", empty_label="دون موديل", required=False
    )
    fallback = ModelChoice(
        None,
        label="الموديل البديل",
        empty_label="دون بديل",
        required=False,
        help_text="يعمل مرة واحدة إذا تعطّل الموديل الأساسي أو كان مزدحمًا.",
    )

    def __init__(self, *args, entries, agent=None, **kwargs):
        super().__init__(*args, **kwargs)
        current = (agent.primary, agent.fallback) if agent else ()
        for name in ("primary", "fallback"):
            self.fields[name].queryset = model_rows(entries, *current)


class TaskForm(forms.Form):
    task = forms.CharField(
        label="مهمة قصيرة",
        max_length=1200,
        widget=forms.Textarea(attrs={"rows": 3}),
    )


class OrchestratorForm(forms.Form):
    primary = ModelChoice(
        None, label="الموديل", empty_label="دون موديل", required=False
    )
    enabled = forms.BooleanField(
        label="يستقبل رسائل الشات",
        required=False,
        help_text="عند التعطيل يعود الشات إلى موديل المحادثة، ويتوقف أي عمل جارٍ للفريق.",
    )
    max_steps = forms.IntegerField(
        label="أقصى عدد خطوات للطلب", min_value=1, max_value=6
    )
    max_cost = UsdField(
        places=2,
        label="أقصى تكلفة للطلب بالدولار",
        help_text="لا يشمل الاشتراكات لأنها دون سعر. يحدّها عدد الخطوات.",
    )

    def __init__(self, *args, entries, lead, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["primary"].queryset = model_rows(entries, lead.primary)


class SuggesterForm(forms.Form):
    primary = ModelChoice(
        None,
        label="الموديل",
        empty_label="دون موديل",
        required=False,
        help_text="ليس شرطًا أن يكون موديل المحادثة. رسائلك تصل إلى بروفايدره.",
    )
    enabled = forms.BooleanField(label="اقترح ملاحظات من رسائلي", required=False)

    def __init__(self, *args, entries, current, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["primary"].queryset = model_rows(entries, current)


class OnSiteForm(forms.Form):
    """Asks which site when there are several. A single one is still named, so that
    a page that was opened earlier never starts something on another."""

    site = forms.ModelChoiceField(
        Site.objects.none(), label="على أنهي موقع؟", required=False, empty_label=None
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        rows = self.fields["site"].queryset = sites.usable()
        self.several = len(rows) > 1
        if not self.several:
            self.fields["site"].widget = forms.HiddenInput()
            self.fields["site"].initial = rows[0].pk if rows else None


class RoutineForm(OnSiteForm):
    goal = forms.CharField(
        label="يعمل إيه؟",
        max_length=1000,
        widget=forms.Textarea(
            attrs={
                "rows": 3,
                "placeholder": "مثال: شوف الرسايل والعقود، ورد على اللي محتاج رد",
            }
        ),
    )
    every = forms.TypedChoiceField(
        label="كل قد إيه؟", choices=Routine.EVERY, coerce=int, initial=24
    )
    at = forms.TimeField(
        label="أول مرة الساعة كام؟",
        initial="09:00",
        widget=forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
    )


class WatcherForm(forms.Form):
    enabled = forms.BooleanField(label="تابع لوحدك", required=False)
    every = forms.TypedChoiceField(
        label="يبص كل قد إيه؟", choices=Watcher.EVERY, coerce=int
    )
    primary = ModelChoice(
        None,
        label="مين يفهم التغيير؟",
        empty_label="نفس موديل المتصفح",
        required=False,
        help_text="بيشتغل بس لما حاجة تتغيّر، فموديل سريع ورخيص يكفي.",
    )

    def __init__(self, *args, entries, current, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["primary"].queryset = model_rows(entries, current)


class WatchForm(OnSiteForm):
    name = forms.CharField(label="اسمها", max_length=100)
    address = forms.CharField(
        label="عنوانها",
        max_length=400,
        widget=forms.TextInput(attrs={"dir": "ltr", "placeholder": "/messages/"}),
        help_text="تقدر تلزق اللينك كامل من متصفحك.",
    )


class OperatorForm(forms.Form):
    primary = ModelChoice(
        None,
        label="الموديل",
        empty_label="دون موديل",
        required=False,
        help_text="يقرأ صفحات الموقع ويقرر الخطوة التالية. المهمة الواحدة قد تحتاج عشرات النداءات.",
    )
    about = forms.CharField(
        label="ما يعرفه عنك",
        max_length=3000,
        required=False,
        widget=forms.Textarea(attrs={"rows": 7}),
        help_text="مهاراتك وخبرتك وأسعارك ووقتك، وما ترفضه من شغل. يستخدمها في العروض، فاكتب الصحيح فقط.",
    )
    max_moves = forms.IntegerField(
        label="أقصى عدد خطوات للمهمة", min_value=5, max_value=200
    )
    max_cost = UsdField(label="أقصى تكلفة للمهمة بالدولار", places=2)
    enabled = forms.BooleanField(label="اسمح باستخدام المتصفح", required=False)

    def __init__(self, *args, entries, current, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["primary"].queryset = model_rows(entries, current)


def secret_field(label):
    return forms.CharField(
        label=label,
        max_length=200,
        required=False,
        strip=False,
        widget=forms.PasswordInput(
            attrs={"autocomplete": "new-password", "dir": "ltr"}
        ),
        help_text="بتتحفظ مشفّرة ومابتوصلش للموديل. سيبها فاضية لو مش هتغيّرها.",
    )


class SiteForm(forms.Form):
    name = forms.CharField(label="اسم الموقع", max_length=60)
    address = forms.CharField(
        label="عنوانه",
        max_length=200,
        widget=forms.TextInput(
            attrs={"dir": "ltr", "placeholder": "https://example.com"}
        ),
        help_text="المتصفح بيفتح العنوان ده وبس.",
    )
    login = forms.CharField(
        label="صفحة الدخول",
        max_length=400,
        initial="/login/",
        widget=forms.TextInput(attrs={"dir": "ltr"}),
        help_text="تقدر تلزق اللينك كامل.",
    )
    username = forms.CharField(
        label="اسم حسابه أو إيميله هناك",
        max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "off", "dir": "ltr"}),
        help_text="حساب خاص بيه هو. لو الموقع طلب كود، هيسألك عليه.",
    )
    password = secret_field("كلمة المرور")
    about = forms.CharField(
        label="بيعمل إيه هناك؟",
        max_length=500,
        required=False,
        widget=forms.Textarea(attrs={"rows": 3}),
        help_text="مثال: سوق شغل حر، بيدوّر فيه على شغل مواقع ويرد على العملا.",
    )
    hosts = forms.CharField(
        label="عناوين تانية الموقع محتاجها",
        max_length=1000,
        required=False,
        widget=forms.Textarea(
            attrs={
                "rows": 2,
                "dir": "ltr",
                "placeholder": "https://accounts.example.com",
            }
        ),
        help_text="اختياري، عنوان في كل سطر. زي صفحة دخول على عنوان تاني. اكتب اللي بتثق فيه بس، لأن كلمة المرور ممكن تتكتب هناك.",
    )
    enabled = forms.BooleanField(
        label="اسمحله يشتغل عليه", required=False, initial=True
    )


class InboxForm(forms.Form):
    host = forms.CharField(
        label="سيرفر استقبال الإيميل (IMAP)",
        max_length=200,
        widget=forms.TextInput(attrs={"dir": "ltr", "placeholder": "imap.example.com"}),
    )
    port = forms.IntegerField(label="البورت", min_value=1, max_value=65535, initial=993)
    username = forms.CharField(
        label="الإيميل",
        max_length=150,
        widget=forms.TextInput(attrs={"autocomplete": "off", "dir": "ltr"}),
    )
    password = secret_field("كلمة المرور")
    enabled = forms.BooleanField(label="يقرا الإيميل ده", required=False, initial=True)


class VoiceForm(forms.Form):
    entry = forms.ChoiceField(label="الصوت", required=False)
    speed = forms.IntegerField(
        label="السرعة بالنسبة المئوية",
        min_value=-50,
        max_value=50,
        help_text="صفر للسرعة العادية، و10 أسرع قليلًا، و-10 أبطأ. لأصوات البروفايدرز فقط.",
    )

    def __init__(self, *args, offered, device, **kwargs):
        super().__init__(*args, **kwargs)
        # The page's script splits the group names into a provider and its voices.
        groups = [
            (f"{provider} · {group}" if group else provider, options)
            for provider, group, options in offered
        ]
        self.fields["entry"].choices = [("", device), *groups]


def plain_name(value):
    """The name enters prompts, commands and the disclosure, so it is only a name."""
    letters = any(char.isalpha() for char in value)
    if not letters or any(
        not (char.isalnum() or char in " -'’" or unicodedata.category(char) == "Mn")
        for char in value
    ):
        raise forms.ValidationError("استخدم حروفًا وأرقامًا ومسافات فقط.")


class PersonaForm(forms.ModelForm):
    based_on = forms.IntegerField(widget=forms.HiddenInput, required=False)

    class Meta:
        model = Persona
        fields = (
            "name_ar",
            "name_en",
            "specialty",
            "style",
            "guidance",
            "greeting_ar",
            "greeting_en",
        )
        labels = {
            "name_ar": "الاسم بالعربية",
            "name_en": "الاسم بالإنجليزية",
            "specialty": "التخصص",
            "style": "أسلوب الكلام",
            "guidance": "تعليمات إضافية",
            "greeting_ar": "التحية بالعربية",
            "greeting_en": "التحية بالإنجليزية",
        }
        help_texts = {
            "name_ar": "تغييره يلزم إعادة إعداد المسودات المنتظرة، لأن جملة التعريف تتغيّر.",
            "guidance": "ما يركّز عليه وما يتجنبه. كل النصوص هنا تصل إلى البروفايدر، فلا تكتب أسرارًا.",
            "greeting_ar": "تظهر عند بدء محادثة جديدة.",
        }
        widgets = {
            "name_en": forms.TextInput(attrs={"dir": "ltr"}),
            "specialty": forms.Textarea(attrs={"rows": 2}),
            "style": forms.Textarea(attrs={"rows": 3}),
            "guidance": forms.Textarea(attrs={"rows": 5}),
            "greeting_ar": forms.Textarea(attrs={"rows": 3}),
            "greeting_en": forms.Textarea(attrs={"rows": 3, "dir": "ltr"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ("name_ar", "name_en"):
            self.fields[name].validators.append(plain_name)

    def clean(self):
        # Browsers send CRLF, which would count twice and differ from the saved text.
        data = super().clean()
        return {
            key: value.replace("\r\n", "\n") if isinstance(value, str) else value
            for key, value in data.items()
        }


class PersonaTrialForm(forms.Form):
    message = forms.CharField(
        label="رسالة للتجربة",
        max_length=1200,
        initial="عرّفني بنفسك.",
        widget=forms.Textarea(attrs={"rows": 2}),
    )


class RouteForm(forms.Form):
    """One main model for each use, and an optional one for outages."""

    chat = ModelChoice(None, label="موديل المحادثة", empty_label="اختر الموديل")
    chat_fallback = ModelChoice(
        None, label="بديل المحادثة", empty_label="دون بديل", required=False
    )
    draft = ModelChoice(None, label="موديل المسودات", empty_label="اختر الموديل")
    draft_fallback = ModelChoice(
        None, label="بديل المسودات", empty_label="دون بديل", required=False
    )

    def __init__(self, *args, entries, **kwargs):
        super().__init__(*args, **kwargs)
        rows = model_rows(entries)
        for field in self.fields.values():
            field.queryset = rows
