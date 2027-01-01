"""Which notes reach a model, and the screens where the owner manages them."""

from uuid import uuid4

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse

from . import conversation, inference, memory, providers, services
from .adapters import ProviderError
from .errors import Conflict
from .models import Brief, Draft, Event, Fact, Project
from .test_delegation import RunSetup, plan

# Long enough that 60 of them do not fit in one request.
FILLER = "اجتماع رقم {}: " + "راجعنا جدول العمل وتقسيم المهام بين أعضاء الفريق. " * 7


class MemorySetup(RunSetup):
    def setUp(self):
        super().setUp()
        self.other = Project.objects.create(name="Other")

    def note(self, body, project="own", **extra):
        project = self.project if project == "own" else project
        pk = project.pk if project else None
        services.update_memory(pk, self.owner, body=body, source="s", **extra)
        return Fact.objects.get(project=project, body=body, active=True)

    def fill(self, count=60, project="own"):
        project = self.project if project == "own" else project
        Fact.objects.bulk_create(
            Fact(project=project, body=FILLER.format(n)[:360], source="s")
            for n in range(count)
        )


class SelectionTests(MemorySetup, TestCase):
    def test_everything_is_sent_while_it_fits(self):
        for number in range(20):
            self.note(f"معلومة {number}")
        facts = memory.notes(self.project)
        self.assertEqual(len(memory.select(facts, "x")), 20)

    def test_the_oldest_note_is_found_among_sixty_large_ones(self):
        price = self.note("الاشتراك الشهري 99 جنيه. ".ljust(359, "ـ") + ".")
        self.fill()
        facts = list(memory.notes(self.project))
        chosen = memory.select(facts, "الباقة بكام في الشهر؟")
        self.assertEqual(chosen[0], price)
        self.assertLessEqual(sum(map(memory.size, chosen)), memory.OUTSIDE_BYTES)
        self.assertNotIn(price, memory.select(facts, "x"))  # Only the newest fit.
        services.pin(price.pk, True)
        facts = list(memory.notes(self.project))
        self.assertEqual(memory.select(facts, "x")[0], price)
        local = memory.select(facts, "x", on_device=True)
        self.assertLessEqual(sum(map(memory.size, local)), memory.LOCAL_BYTES)
        self.assertEqual(local[0], price)

    def test_search_ignores_spelling_variants(self):
        fact = self.note("الإِشعاراتُ تُرسل عبر البريد")
        facts = memory.notes(self.project)
        self.assertEqual(memory.search(facts, "الاشعارات بريد"), [fact])
        self.assertEqual(memory.search(facts, "اشعارات هاتف"), [])
        self.assertEqual(memory.search(facts, ""), [fact])


class RequestTests(MemorySetup, TestCase):
    def setUp(self):
        super().setUp()
        self.note("OWN-NOTE")
        self.note("GENERAL-NOTE", None)
        self.note("OTHER-NOTE", self.other)

    def test_a_request_gets_its_own_and_general_notes_only(self):
        providers.set_route(self.owner, "chat", self.entry("One", notes=True), None)
        self.replies = ["Hi"]
        self.assertTrue(self.say("Hello").json()["shared_notes"])
        self.assertIn("OWN-NOTE", self.seen())
        self.assertIn("GENERAL-NOTE", self.seen())
        self.assertNotIn("OTHER-NOTE", self.seen())

    def test_nothing_is_sent_to_a_provider_that_is_not_allowed(self):
        providers.set_route(self.owner, "chat", self.entry("One"), None)
        self.replies = ["Hi"]
        self.assertFalse(self.say("Hello").json()["shared_notes"])
        self.assertNotIn("NOTE", self.seen())

    def test_each_model_in_a_fallback_gets_what_it_may_see(self):
        first, spare = self.entry("One"), self.entry("Two", notes=True)
        providers.set_route(self.owner, "draft", first, spare)
        self.replies = [ProviderError("unavailable"), "Draft"]
        self.say("Draft: a guide")
        self.assertNotIn("NOTE", self.seen(0))
        self.assertIn("GENERAL-NOTE", self.seen(1))
        sources = Draft.objects.get().evidence.values_list("body", flat=True)
        self.assertEqual(set(sources), {"OWN-NOTE", "GENERAL-NOTE"})

    def test_team_steps_and_evidence(self):
        lead, one = self.entry("Lead", notes=True), self.entry("One", notes=True)
        self.enable(lead, one)
        price = self.note("UNIQUE-PRICE is 99 " + "ض" * 340)
        self.fill()
        self.begin(plan((1, "Explain the UNIQUE-PRICE", [])))
        self.assertNotIn("UNIQUE-PRICE", self.seen())
        self.finish("TEXT")
        self.assertIn("UNIQUE-PRICE is 99", self.seen())
        self.assertNotIn("OTHER-NOTE", self.seen())
        draft = Draft.objects.get()
        self.assertTrue(draft.evidence.contains(price))
        self.assertFalse(draft.evidence.filter(body="OTHER-NOTE").exists())

    def test_history_is_longer_for_an_outside_model(self):
        for number in range(14):
            self.project.turns.create(
                request_id=uuid4(),
                prompt=f"Q{number}-",
                reply="r" * 400 + f"END{number}-",
                language="en",
                kind="chat",
                memory_version=9,
            )

        def text(**options):
            return str(
                inference.messages(self.project, "x", "en", False, [], **options)
            )

        outside, local = text(on_device=False), text(on_device=True)
        self.assertIn("Q2-", outside)
        self.assertNotIn("Q1-", outside)
        self.assertIn("END13-", outside)
        self.assertNotIn("Q9-", local)
        self.project.turns.update(reply="ج" * 1200)
        turns = inference.messages(self.project, "x", "en", False, [], on_device=False)[
            1
        ]
        size = sum(len(turn["content"].encode()) for turn in turns)
        self.assertLessEqual(size, inference.HISTORY_BYTES)
        self.assertGreater(len(turns), 1)


class ChangeTests(MemorySetup, TestCase):
    def versions(self):
        rows = Project.objects.filter(pk__in=[self.project.pk, self.other.pk])
        return list(
            rows.order_by("pk").values_list("memory_version", "context_version")
        )

    def test_a_general_change_reaches_every_project(self):
        fact = self.note("عامة", None)
        self.assertEqual(self.versions(), [(1, 0), (1, 0)])
        services.update_memory(None, self.owner, fact_id=fact.pk)
        self.assertEqual(self.versions(), [(2, 2), (2, 2)])
        self.note("خاصة")
        self.assertEqual(self.versions(), [(3, 2), (2, 2)])

    def test_a_general_change_makes_waiting_drafts_old(self):
        brief, _ = services.submit(self.other, "r", "docs", "نص", self.owner)
        services.step()
        draft = brief.drafts.get()
        self.note("عامة", None)
        with self.assertRaises(Conflict):
            services.review(brief.pk, draft.pk, "accept", self.owner)

    def test_an_edit_keeps_the_old_text_as_history(self):
        old = self.note("السعر 99")
        services.pin(old.pk, True)
        services.update_memory(
            self.project.pk, self.owner, fact_id=old.pk, body="السعر 120", source="s"
        )
        new = memory.notes(self.project).get()
        self.assertEqual((new.body, new.pinned), ("السعر 120", True))
        old.refresh_from_db()
        self.assertEqual((old.body, old.active), ("السعر 99", False))
        self.assertEqual(self.versions()[0], (2, 2))  # One change, not two.
        kinds = list(Event.objects.values_list("kind", flat=True)[:2])
        self.assertEqual(kinds, ["learned", "retired"])

    def test_refused_changes_leave_nothing_behind(self):
        fact = self.note("أ")
        self.note("عامة", None)
        before = self.versions()
        for project, options in (
            (self.project, {"body": "أ", "source": "s"}),
            (self.project, {"body": "عامة", "source": "s"}),  # Already general.
            (self.project, {"fact_id": fact.pk, "body": "عامة", "source": "s"}),
            (self.project, {"fact_id": fact.pk, "body": "أ", "source": "s"}),
            (self.other, {"fact_id": fact.pk}),
            (None, {"fact_id": fact.pk}),
        ):
            with self.subTest(options), self.assertRaises(Conflict):
                services.update_memory(
                    project.pk if project else None, self.owner, **options
                )
        fact.refresh_from_db()
        self.assertTrue(fact.active)
        self.assertEqual(self.versions(), before)

    def test_database_refuses_two_equal_general_notes(self):
        self.note("عامة", None)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Fact.objects.create(body="عامة", source="s")

    def test_remember_does_not_repeat_a_general_note(self):
        self.note("الشحن 3 أيام", None)
        self.say("افتكر إن الشحن 3 أيام", language="ar")
        self.assertEqual(Fact.objects.count(), 1)
        self.assertEqual(conversation.activity(self.project)["memory"], 1)


class MemoryPageTests(MemorySetup, TestCase):
    def act(self, fact, action, **data):
        url = reverse("note", args=[fact.pk])
        return self.client.post(url, {"action": action} | data, follow=True)

    def test_add_search_pin_edit_and_retire(self):
        own, general = reverse("memory", args=[self.project.pk]), "/memory/"
        for url, body in ((own, "خاصة <b>"), (general, "عامة")):
            self.client.post(url, {"body": body, "source": "s"})
        page = self.client.get(own)
        self.assertContains(page, "خاصة &lt;b&gt;")
        self.assertNotContains(page, '<strong dir="auto">عامة')
        self.assertContains(page, "الملاحظات العامة</a> (1)")
        self.assertContains(self.client.get(general), '<strong dir="auto">عامة')
        self.assertContains(self.client.get(own + "?q=خاصه"), "1 نتيجة")
        self.assertContains(self.client.get(own + "?q=zzz"), "لا توجد ملاحظة")

        fact = Fact.objects.get(project=self.project)
        self.assertContains(self.act(fact, "pin"), "مثبّتة")
        self.assertNotContains(self.act(fact, "unpin"), "مثبّتة<")
        self.assertContains(self.act(fact, "edit", body="", source="s"), "لم يُحفظ")
        page = self.act(fact, "edit", body="معدلة", source="s")
        self.assertContains(page, "معدلة")
        self.assertContains(self.act(fact, "retire"), "لم تعد متاحة")
        new = Fact.objects.get(project=self.project, active=True)
        self.assertNotContains(self.act(new, "retire"), "معدلة")
        shared = Fact.objects.get(project=None)
        self.assertEqual(self.act(shared, "retire").redirect_chain[0][0], general)
        url = reverse("note", args=[shared.pk])
        self.assertEqual(self.client.post(url, {"action": "x"}).status_code, 400)
        self.assertEqual(self.client.get(url).status_code, 405)

    def test_overflow_is_shown_and_pages_keep_the_search(self):
        self.fill(65)
        url = reverse("memory", args=[self.project.pk])
        page = self.client.get(url)
        self.assertContains(page, "أكبر من مساحة الطلب")
        self.assertContains(page, "تُرسل حسب الرسالة")
        self.assertEqual(len(page.context["rows"]), 30)
        page = self.client.get(url + "?q=اجتماع&page=2")
        self.assertContains(page, "&page=3")
        self.assertIn("q=%D8", page.content.decode())

    def test_login_is_required(self):
        fact = self.note("أ")
        self.client.logout()
        for url in ("/memory/", reverse("note", args=[fact.pk])):
            self.assertEqual(
                self.client.post(url, {"action": "retire"}).status_code, 302
            )
        fact.refresh_from_db()
        self.assertTrue(fact.active)

    def test_draft_lists_the_notes_it_could_use(self):
        self.note("عامة", None)
        brief, _ = services.submit(self.project, "r", "docs", "نص", self.owner)
        services.step()
        page = self.client.get(reverse("detail", args=[brief.pk]))
        self.assertContains(page, "· عامة")
        self.assertEqual(Brief.objects.get().state, "review")
