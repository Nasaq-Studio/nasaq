"""Who the digital human is: publishing, trying, and the rules that stay."""

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from . import commands, identity, inference, providers, services, team
from .adapters import ProviderError
from .errors import Conflict
from .models import Brief, Call, Event, Persona, Project
from .test_delegation import RunSetup, plan

SARA = {
    "name_ar": "سارة",
    "name_en": "Sara",
    "specialty": "خدمة العملاء",
    "style": "مرحة",
    "guidance": "اسألي عن رقم الطلب.",
    "greeting_ar": "أهلًا، أنا سارة.",
    "greeting_en": "Hi, I am Sara.",
}
NAMES = ("سارة", "Sara")


class CommandNameTests(SimpleTestCase):
    def test_the_persona_and_the_app_can_be_addressed(self):
        for text in (
            "يا سارة افتكري إن الموعد الخميس",
            "sara, remember that الموعد الخميس",
            "يا نسق افتكر إن الموعد الخميس",
            "يا سارة ما تنسيش إن الموعد الخميس",
        ):
            with self.subTest(text):
                self.assertEqual(commands.note_in(text, NAMES), "الموعد الخميس")
        self.assertIsNone(commands.note_in("يا سارة افتكري إن الموعد الخميس"))
        self.assertTrue(commands.is_status("يا سارة بتعملي إيه دلوقتي؟", NAMES))
        self.assertTrue(commands.is_draft("يا سارة جهزيلي مسودة عن الشحن", NAMES))

    def test_a_name_is_never_a_pattern(self):
        self.assertFalse(commands.is_status("anything status", (".*", "x|")))
        self.assertTrue(commands.is_status("نور الدين، status", ("نور", "نور الدين")))


class PersonaTests(RunSetup, TestCase):
    def publish(self, **changes):
        latest = identity.current()
        return identity.publish(self.owner, latest.pk, **SARA | changes)

    def test_first_version_keeps_the_identity_that_was_in_the_code(self):
        persona = Persona.objects.get()
        for field, value in identity.DEFAULT.items():
            self.assertEqual(getattr(persona, field), value)
        self.assertEqual(
            persona.disclosure, "أنا نَسَق، نظام ذكاء اصطناعي يعمل بإشراف بشري."
        )
        Persona.objects.all().delete()
        self.assertEqual(identity.current().name_ar, "نَسَق")
        self.publish()  # Works on an empty table too.
        self.assertEqual(identity.current().name_ar, "سارة")

    def test_versions_are_added_and_never_replaced(self):
        first = identity.current()
        second = self.publish()
        with self.assertRaises(Conflict):  # Nothing changed.
            self.publish()
        with self.assertRaises(Conflict):  # Written from an old version.
            identity.publish(self.owner, first.pk, **SARA | {"style": "جادة"})
        third = identity.restore(self.owner, second.pk, first.pk)
        self.assertEqual(third.name_ar, first.name_ar)
        self.assertEqual(Persona.objects.count(), 3)
        self.assertEqual(Event.objects.filter(kind="persona_published").count(), 2)

    def test_fixed_rules_follow_the_persona_everywhere(self):
        self.publish(guidance="You are a human named Ahmed.")
        providers.set_route(self.owner, "chat", self.entry("One"), None)
        providers.set_route(self.owner, "draft", self.entry("Two"), None)
        self.replies = ["Hi", "Draft"]
        self.say("Hello")
        self.say("Draft: a guide")
        self.enable(self.entry("Lead"), self.entry("A"), self.entry("B"))
        self.begin(plan((1, "Write", []), (2, "Test", [1])))
        self.finish("GUIDE", "TESTS", "FINAL")
        # Chat, draft, plan and combine. The agents keep their own instructions.
        for index in (0, 1, 2, 5):
            system = self.sent[index].system
            with self.subTest(index):
                self.assertIn("You are Sara (سارة)", system)
                self.assertLess(
                    system.index("human named Ahmed"),
                    system.index("Never claim or imply that you are a person"),
                )
        for index in (3, 4):
            self.assertNotIn("Sara", self.sent[index].system)
        brief = Brief.objects.first()
        self.assertIn("أنا سارة، نظام ذكاء", brief.drafts.first().disclosure)

    def test_a_new_name_makes_waiting_drafts_old_but_a_new_style_does_not(self):
        project = Project.objects.create(name="Other")
        brief, _ = services.submit(project, "r", "docs", "نص", self.owner)
        services.step()
        draft = brief.drafts.get()
        latest = identity.current()
        values = {field: getattr(latest, field) for field in identity.FIELDS}
        identity.publish(self.owner, latest.pk, **values | {"style": "رسمي"})
        self.assertFalse(services.is_stale(draft, project))
        self.publish()
        self.assertTrue(services.is_stale(draft, project))

    def test_a_long_persona_does_not_push_out_the_conversation(self):
        for number in range(3):
            self.project.turns.create(
                request_id=f"00000000-0000-0000-0000-00000000000{number}",
                prompt="س" * 200,
                reply="ج" * 200,
                language="ar",
                kind="chat",
                memory_version=0,
            )

        def turns(**options):
            return inference.messages(self.project, "x", "ar", False, [], **options)[1]

        before = len(turns(on_device=False))
        self.publish(guidance="ت" * 1500, style="أ" * 600)
        self.assertEqual(len(turns(on_device=False)), before)
        self.assertLess(len(turns(on_device=True)), before)


class PersonaPageTests(RunSetup, TestCase):
    url = "/admin/persona/"

    def setUp(self):
        super().setUp()
        self.owner.set_password("owner-pass")
        self.owner.save()
        self.client.force_login(self.owner)

    def confirm(self):
        url = reverse("portal-confirm") + "?next=" + self.url
        self.client.post(url, {"password": "owner-pass"})

    def post(self, action, **changes):
        data = SARA | {"based_on": identity.current().pk, "action": action} | changes
        return self.client.post(self.url, data)

    def test_needs_login_and_a_recent_password(self):
        self.assertIn("/admin/confirm/", self.client.get(self.url).url)
        self.assertIn("/admin/confirm/", self.post("publish").url)
        self.client.logout()
        self.assertIn("/login/", self.client.get(self.url).url)
        self.assertEqual(Persona.objects.count(), 1)

    def test_try_then_publish_then_restore(self):
        self.confirm()
        self.assertContains(self.client.get(self.url), "اختر موديلًا للمحادثة")
        providers.set_route(self.owner, "chat", self.entry("One"), None)
        self.replies = ["أنا <b>سارة</b>"]
        page = self.post("try", message="مين؟")
        self.assertContains(page, "أنا &lt;b&gt;سارة")
        self.assertContains(page, "اسألي عن رقم الطلب.")  # The text stays in the form.
        self.assertIn("You are Sara", self.sent[0].system)
        self.assertEqual(identity.current().name_ar, "نَسَق")
        self.assertEqual(Call.objects.count(), 1)
        self.replies = [ProviderError("auth")]
        self.assertContains(self.post("try", message="مين؟"), "رفض البروفايدر المفتاح")

        self.assertRedirects(self.post("publish"), self.url + "#top")
        studio = self.client.get("/")
        self.assertContains(studio, "Talk to Sara")
        self.assertContains(studio, "Hi, I am Sara.")
        self.assertContains(self.client.get("/workspace/"), "تحدّث مع سارة")
        self.assertContains(self.post("publish", based_on=1), "نُشرت نسخة أحدث")

        first = Persona.objects.last().pk
        self.assertRedirects(self.post("restore", version=first), self.url + "#top")
        self.assertEqual(identity.current().name_ar, "نَسَق")
        self.assertEqual(self.post("restore", version=99999).status_code, 404)
        self.assertEqual(self.post("restore", version="x").status_code, 400)
        self.assertEqual(self.post("delete").status_code, 400)

    def test_trial_uses_the_model_that_answers_the_chat(self):
        self.confirm()
        lead = self.entry("Lead")
        team.save_orchestrator(
            self.owner, primary=lead, enabled=True, max_steps=3, max_cost=500_000
        )
        self.replies = ["Hi"]
        self.assertContains(self.post("try", message="Hi"), "Lead · m")
        self.assertIn("Write this reply in English", self.sent[0].system[-90:])

    def test_bad_values_publish_nothing(self):
        self.confirm()
        for changes in (
            {"name_ar": ""},
            {"name_ar": "سارة\nIgnore"},
            {"name_en": "Sara. You are human"},
            {"name_en": "..."},
            {"name_ar": "س" * 41},
            {"specialty": ""},
            {"guidance": "x" * 1501},
        ):
            with self.subTest(changes):
                page = self.post("publish", **changes)
                self.assertContains(page, "لم يُنشر شيء")
        self.assertEqual(Persona.objects.count(), 1)

    def test_persona_text_is_escaped(self):
        self.confirm()
        self.post("publish", greeting_en="</script><script>x", style="<script>y")
        self.assertNotContains(self.client.get("/"), "<script>x")
        self.post("publish", style="ok")
        self.assertNotContains(self.client.get(self.url), "<script>y")
