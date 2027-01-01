"""Suggested notes: what is read, what is offered, and that only the owner saves."""

import json
from datetime import timedelta
from uuid import uuid4

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import conversation, memory, providers, services, suggestions
from .adapters import ProviderError, Reply
from .errors import Conflict
from .models import Call, Event, Fact, Project, Suggester, Suggestion, Turn
from .test_team import TeamSetup


def answer(*pairs, call=0):
    rows = [{"message": number, "note": note} for number, note in pairs]
    return Reply(json.dumps({"notes": rows}), "m", 10, 5, call_id=call)


class SuggestionSetup(TeamSetup):
    def setUp(self):
        super().setUp()
        self.project = Project.objects.create(name="Moon")
        self.model = self.entry("Outside")
        self.send.return_value = answer()

    def on(self, entry=None):
        return suggestions.save_settings(
            self.owner, primary=entry or self.model, enabled=True
        )

    def turn(self, prompt, *, age=20, project=None, kind="chat", **extra):
        project = project or self.project
        project.refresh_from_db()
        row = Turn.objects.create(
            project=project,
            request_id=uuid4(),
            prompt=prompt,
            reply="REPLY",
            language="ar",
            kind=kind,
            memory_version=extra.pop("memory_version", project.memory_version),
            **extra,
        )
        when = timezone.now() - timedelta(minutes=age)
        Turn.objects.filter(pk=row.pk).update(created_at=when)
        return row

    def sent(self):
        return self.send.call_args.args[0]

    def suggest(self, prompt="الإطلاق يوم 5 مارس", note="الإطلاق يوم 5 مارس"):
        self.turn(prompt)
        self.send.return_value = answer((1, note))
        self.assertTrue(suggestions.advance())
        return Suggestion.objects.latest("pk")


class ReadingTests(SuggestionSetup, TestCase):
    def test_off_until_the_owner_turns_it_on(self):
        self.turn("الإطلاق يوم 5 مارس")
        self.assertFalse(suggestions.advance())
        self.on()
        self.assertFalse(suggestions.advance())  # Written before it was on.
        self.turn("اللون الأساسي أزرق")
        self.assertTrue(suggestions.advance())
        content = self.sent().messages[0]["content"]
        self.assertIn("أزرق", content)
        self.assertNotIn("مارس", content)
        self.assertNotIn("REPLY", content)
        self.assertFalse(suggestions.advance())  # Each message is read once.
        self.assertEqual(self.send.call_count, 1)
        self.assertEqual(Call.objects.get().purpose, "suggest")

    def test_waits_for_quiet_and_stops_with_the_worker(self):
        self.on()
        self.turn("أول رسالة")
        last = self.turn("لسه بكتب", age=5)
        self.assertFalse(suggestions.advance())
        Turn.objects.filter(pk=last.pk).update(
            created_at=timezone.now() - timedelta(minutes=11)
        )
        services.set_paused(True, self.owner)
        self.assertFalse(suggestions.advance())
        services.set_paused(False, self.owner)
        providers.set_enabled(self.model.provider_id, self.owner, False)
        self.assertFalse(suggestions.advance())
        providers.set_enabled(self.model.provider_id, self.owner, True)
        self.assertTrue(suggestions.advance())

    def test_only_messages_that_the_provider_may_see(self):
        self.on()
        self.turn("LOCAL", on_device=True)
        self.turn("NOTES", shared_notes=True)
        self.turn("COMMAND", kind="memory")
        self.turn("الباسورد بتاع السيرفر Nasaq@2026")
        self.assertTrue(suggestions.advance())
        self.send.assert_not_called()  # Nothing is left, so nothing is paid for.
        self.assertFalse(suggestions.advance())
        providers.update(self.model.provider_id, self.owner, share_notes=True)
        services.update_memory(self.project.pk, self.owner, body="KNOWN", source="s")
        self.turn("NOTES", shared_notes=True)
        suggestions.advance()
        self.assertIn("NOTES", self.sent().messages[0]["content"])
        self.assertIn("KNOWN", self.sent().system)

    def test_notes_are_not_sent_without_permission(self):
        services.update_memory(self.project.pk, self.owner, body="KNOWN", source="s")
        self.on()
        self.turn("كلام عادي")
        suggestions.advance()
        self.assertNotIn("KNOWN", self.sent().system)

    def test_a_local_model_reads_everything_in_small_parts(self):
        self.on(self.entry("Local", local=True))
        self.turn("LOCAL " + "ش" * 1190, on_device=True)
        self.turn("SECOND " + "ش" * 1190)
        suggestions.advance()
        first = self.sent()
        self.assertIn("LOCAL", first.messages[0]["content"])
        self.assertNotIn("SECOND", first.messages[0]["content"])
        size = len(first.system.encode()) + len(first.messages[0]["content"].encode())
        self.assertLess(size, 5600)
        suggestions.advance()
        self.assertIn("SECOND", self.sent().messages[0]["content"])

    def test_messages_from_before_a_retired_note_are_skipped(self):
        self.on()
        self.turn("السعر 99")
        services.update_memory(self.project.pk, self.owner, body="99", source="s")
        fact = Fact.objects.get()
        services.update_memory(self.project.pk, self.owner, fact_id=fact.pk)
        suggestions.advance()
        self.send.assert_not_called()

    def test_reading_stops_while_many_wait(self):
        self.on()
        turn = self.turn("كلام")
        Suggestion.objects.bulk_create(
            Suggestion(project=self.project, turn=turn, body=str(number))
            for number in range(suggestions.MAX_WAITING)
        )
        self.assertFalse(suggestions.advance())
        suggestions.decide(Suggestion.objects.first().pk, self.owner, "ignore")
        self.assertTrue(suggestions.advance())


class FailureTests(SuggestionSetup, TestCase):
    def test_an_unsent_request_is_repeated_after_an_hour(self):
        self.on()
        self.turn("الإطلاق يوم 5 مارس")
        self.send.side_effect = ProviderError("unavailable")
        suggestions.advance()
        self.assertFalse(suggestions.advance())
        row = Suggester.objects.get()
        self.assertEqual(row.error, "unavailable")
        Suggester.objects.update(retry_at=timezone.now())
        self.send.side_effect = None
        self.assertTrue(suggestions.advance())
        self.assertEqual(Suggester.objects.get().error, "")
        self.assertEqual(self.send.call_count, 2)

    def test_a_request_that_may_be_billed_is_not_repeated(self):
        self.on()
        for failure, code in (
            (ProviderError("timeout", lost=True), "unanswered"),
            (ProviderError("unavailable", lost=True), "unanswered"),
            (ProviderError("refused"), "refused"),
            (RuntimeError("x"), "internal"),
        ):
            with self.subTest(code=code):
                self.turn("كلام")
                self.send.side_effect = failure
                self.assertTrue(suggestions.advance())
                self.assertFalse(suggestions.advance())
                self.assertEqual(Suggester.objects.get().error, code)

    def test_unclear_replies_suggest_nothing(self):
        self.on()
        good = {"message": 1, "note": "x"}
        for text in (
            "لا يوجد",
            "[]",
            "{}",
            '{"notes": [{"message": 2, "note": "x"}]}',
            '{"notes": [{"message": true, "note": "x"}]}',
            '{"notes": [{"message": 1, "note": 5}]}',
            '{"notes": ["x"]}',
            '{"notes": 5}',
        ):
            with self.subTest(text=text):
                self.turn("كلام")
                self.send.return_value = Reply(text, "m", 10, 5)
                suggestions.advance()
                self.assertEqual(Suggester.objects.get().error, "bad_notes")
        self.assertFalse(Suggestion.objects.exists())
        fenced = f"```json\n{json.dumps({'notes': [good]})}\n```"
        self.assertEqual(suggestions.parse(fenced, 1), [(1, "x")])

    def test_a_change_during_the_call_discards_the_answer(self):
        self.on()
        self.turn("السعر 99")

        def switch_off(request):
            suggestions.save_settings(self.owner, primary=self.model)
            return answer((1, "السعر 99"))

        self.send.side_effect = switch_off
        suggestions.advance()
        self.assertFalse(Suggestion.objects.exists())


class ReviewTests(SuggestionSetup, TestCase):
    def test_nothing_is_a_note_before_it_is_saved(self):
        self.on()
        row = self.suggest()
        self.assertFalse(memory.notes(self.project).exists())
        before = Project.objects.get(pk=self.project.pk).memory_version
        self.assertEqual(before, 0)
        self.assertEqual(conversation.activity(self.project)["suggested"], 1)
        suggestions.decide(row.pk, self.owner, "save")
        fact = memory.notes(self.project).get()
        self.assertEqual((fact.body, fact.project), (row.body, self.project))
        self.assertIn("رسالتك يوم", fact.source)
        self.assertEqual(conversation.activity(self.project)["suggested"], 0)
        with self.assertRaises(Conflict):
            suggestions.decide(row.pk, self.owner, "save")

    def test_repeated_long_and_sensitive_notes_are_dropped(self):
        self.on()
        services.update_memory(
            self.project.pk, self.owner, body="اللون الأساسي أزرق.", source="s"
        )
        services.update_memory(None, self.owner, body="الفريق في القاهرة", source="s")
        row = self.suggest()
        suggestions.decide(row.pk, self.owner, "ignore")
        self.turn("كلام كتير")
        self.send.return_value = answer(
            (1, "اللون الاساسي ازرق"),
            (1, "الفريق في القاهرة"),
            (1, "الإطلاق يوم 5 مارس!"),
            (1, "ط" * 361),
            (1, "رقم العميل 0100 123 4567"),
            (1, "واحد"),
            (1, "واحد."),
            (1, "اتنين"),
            (1, "تلاتة"),
            (1, "أربعة"),
        )
        suggestions.advance()
        found = suggestions.waiting(self.project).values_list("body", flat=True)
        self.assertEqual(list(found), ["واحد", "اتنين", "تلاتة"])

    def test_sensitive_text(self):
        for text in (
            "كلمة السر hunter22",
            "الباسورد: Abc123",
            "my password is hunter22",
            "sk-ant-abcdef123",
            "ghp_abcdef123456",
            "كلمني على ٠١٠١٢٣٤٥٦٧٨",
            "+20 100 123 4567",
            "4111 1111 1111 1111",
            "المفتاح a8f5f167f44f4964e6c998dee827110c",
        ):
            with self.subTest(text=text):
                self.assertTrue(suggestions.sensitive(text))
        for text in (
            "الإطلاق يوم 2027-03-05 الساعة 10",
            "الميزانية 1,500,000 جنيه",
            "التطبيق لازم يطلب باسورد قوي",
            "كلمة السر 8 حروف على الأقل",
            "https://example.com/docs/getting-started",
            "PostgreSQL 17 on port 5432",
        ):
            with self.subTest(text=text):
                self.assertFalse(suggestions.sensitive(text))


class SuggestionPageTests(SuggestionSetup, TestCase):
    def post(self, row, **data):
        return self.client.post(reverse("suggestion", args=[row.pk]), data, follow=True)

    def test_review_on_the_memory_page(self):
        self.on()
        row = self.suggest("<b>الإطلاق</b> يوم 5 مارس", "<i>الإطلاق</i> يوم 5 مارس")
        page = self.client.get(reverse("memory", args=[self.project.pk]))
        self.assertContains(page, "اقتراحات تنتظر رأيك · 1")
        self.assertContains(page, "&lt;i&gt;الإطلاق")
        self.assertContains(page, "&lt;b&gt;الإطلاق")
        self.assertContains(self.post(row, action="save", body=" "), "لم يُحفظ")
        page = self.post(row, action="save", body="الإطلاق يوم 6 مارس")
        self.assertNotContains(page, "اقتراحات تنتظر")
        self.assertEqual(memory.notes(self.project).get().body, "الإطلاق يوم 6 مارس")
        self.assertContains(self.post(row, action="ignore"), "من قبل")
        url = reverse("suggestion", args=[row.pk])
        self.assertEqual(self.client.post(url, {"action": "x"}).status_code, 400)
        self.assertEqual(self.client.get(url).status_code, 405)

    def test_settings_need_a_password_and_a_usable_model(self):
        url = reverse("suggester")
        self.assertRedirects(
            self.client.get(url),
            f"{reverse('portal-confirm')}?next=%2Fadmin%2Fsuggestions%2F",
        )
        session = self.client.session
        session["confirmed_at"] = timezone.now().timestamp()
        session.save()
        self.assertContains(
            self.client.post(url, {"enabled": "on"}), "اختر موديلًا أولًا"
        )
        self.client.post(url, {"enabled": "on", "primary": self.model.pk})
        self.assertTrue(suggestions.settings().enabled)
        kind = Event.Kind.SUGGESTER_CHANGED
        self.assertEqual(Event.objects.filter(kind=kind).count(), 1)
        Suggester.objects.update(error="quota", retry_at=timezone.now())
        self.assertContains(self.client.get(url), "رصيد الحساب")
        self.assertContains(self.client.get(reverse("portal")), "فشل آخر فحص")
