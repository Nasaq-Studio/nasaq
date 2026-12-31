"""The monthly spending limit, what is charged against it, and the usage page."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.db import connection, connections
from django.test import (
    Client,
    TestCase,
    TransactionTestCase,
    override_settings,
)
from django.urls import reverse

from . import gateway, inference, providers, usage
from .adapters import ProviderError, Reply, Request
from .models import Call, ModelEntry, Provider, Runtime

PRICE = {"input_price": 1_000_000, "output_price": 1_000_000}  # 1 micro-USD a token.


class Metered:
    def setUp(self):
        self.owner = get_user_model().objects.create_user("owner")
        master = Fernet.generate_key().decode()
        self.enterContext(patch("desk.vault.secret", return_value=master))
        self.enterContext(patch.dict("desk.gateway._slots", clear=True))
        self.outcome = Reply("ok", "m", 30, 20, "req")
        self.send = Mock(side_effect=self.answer)
        adapter = Mock(generate=self.send)
        self.enterContext(patch("desk.gateway.adapter_for", return_value=adapter))

    def answer(self, request):
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome

    def entry(self, name="Main", kind="anthropic", limit=1_000_000, **options):
        prices = options.pop("prices", PRICE)
        key = "" if kind.endswith("_cli") else "sk-test-key-123456"
        row = providers.create(self.owner, name, kind, key=key, **options)
        Provider.objects.filter(pk=row.pk).update(monthly_limit=limit, enabled=True)
        entry = providers.save_model(
            row.pk, self.owner, "m", max_output=1000, enabled=True, **prices
        )
        return ModelEntry.objects.select_related("provider").get(pk=entry.pk)

    def highest(self, entry):
        turn = {"role": "user", "content": "Hi"}
        return usage.highest_cost(entry, Request("", [turn], "m", 1000, 60))

    def ask(self, entry):
        return gateway.generate(entry, "chat", "", [{"role": "user", "content": "Hi"}])


class ConcurrentCapTests(Metered, TransactionTestCase):
    def test_two_simultaneous_calls_cannot_exceed_the_limit_together(self):
        entry = self.entry()
        # Room for one call, but not for two.
        limit = self.highest(entry) * 3 // 2
        Provider.objects.update(monthly_limit=limit)
        barrier = Barrier(2, timeout=10)
        real = usage.committed

        def slow(provider):
            total = real(provider)
            # Without the row lock both calls read the total before either reserves.
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_sleep(0.3)")
            return total

        def run(_):
            try:
                barrier.wait()
                self.ask(entry)
                return "sent"
            except ProviderError as exc:
                return exc.code
            finally:
                connections.close_all()

        self.outcome = ProviderError("timeout", lost=True)
        with (
            patch("desk.usage.committed", slow),
            ThreadPoolExecutor(max_workers=2) as pool,
        ):
            results = list(pool.map(run, range(2)))
        self.assertCountEqual(results, ["timeout", "spend_cap"])
        self.assertEqual(self.send.call_count, 1)
        self.assertLessEqual(usage.committed(entry.provider), limit)

    def test_reservation_is_committed_before_sending(self):
        entry = self.entry()

        def answer(request):
            self.assertFalse(connection.in_atomic_block)
            call = Call.objects.get()
            self.assertEqual((call.state, call.cost), ("reserved", None))
            self.assertEqual(call.reserved_cost, self.highest(entry))
            return self.outcome

        self.send.side_effect = answer
        self.ask(entry)
        self.assertEqual(Call.objects.get().state, "done")


class SettlementTests(Metered, TestCase):
    def test_limit_is_exact_and_refusal_sends_and_records_nothing(self):
        entry = self.entry()
        highest = self.highest(entry)
        Provider.objects.update(monthly_limit=highest - 1)
        with self.assertRaisesMessage(ProviderError, "spend_cap"):
            self.ask(entry)
        self.assertFalse(self.send.called or Call.objects.exists())
        Provider.objects.update(monthly_limit=highest)
        self.ask(entry)
        self.assertEqual(usage.committed(entry.provider), 50)
        with self.assertRaisesMessage(ProviderError, "spend_cap"):
            self.ask(entry)

    def test_what_each_outcome_charges(self):
        entry = self.entry()
        highest = self.highest(entry)
        used = Reply("half", "m", 30, 20)
        for outcome, state, charged in (
            (Reply("ok", "m", 30, 20), "done", 50),
            (Reply("ok", "m", None, None), "done", highest),
            (Reply("ok", "m", 30, None), "done", highest),
            (ProviderError("auth"), "failed", 0),
            (ProviderError("refused", reply=used), "failed", 50),
            (ProviderError("timeout", lost=True), "lost", highest),
            (RuntimeError("bug"), "lost", highest),
        ):
            with self.subTest(repr(outcome)):
                Call.objects.all().delete()
                self.outcome = outcome
                try:
                    self.ask(entry)
                except (ProviderError, RuntimeError) as exc:
                    self.assertIs(exc, outcome)
                self.assertEqual(Call.objects.get().state, state)
                self.assertEqual(usage.committed(entry.provider), charged)

    def test_highest_cost_covers_arabic_text(self):
        entry = self.entry()
        text = "نص عربي" * 50
        request = Request(text, [], "m", 10, 60)
        self.assertGreaterEqual(
            usage.highest_cost(entry, request), len(text.encode()) + 10
        )

    def test_providers_and_months_have_separate_totals(self):
        entry, other = self.entry(), self.entry("Other")
        self.ask(entry)
        self.assertEqual(usage.committed(other.provider), 0)
        cairo = ZoneInfo("Africa/Cairo")
        start, end = usage.month()
        self.assertEqual((start.day, start.hour, end.day), (1, 0, 1))
        self.assertEqual(
            usage.month(2026, 12),
            (datetime(2026, 12, 1, tzinfo=cairo), datetime(2027, 1, 1, tzinfo=cairo)),
        )
        for moment, total in ((start, 50), (start - timedelta(seconds=1), 0)):
            Call.objects.update(created_at=moment)
            self.assertEqual(usage.committed(entry.provider), total)

    def test_subscriptions_and_local_models_are_not_limited(self):
        none = {"input_price": None, "output_price": None}
        mine = self.entry("Mine", "claude_cli", limit=0, prices=none)
        local = self.entry(
            "Local",
            "openai_compatible",
            limit=0,
            prices=none,
            base_url="http://model:8080/v1",
        )
        for entry, billing in ((mine, "subscription"), (local, "local")):
            self.ask(entry)
            call = entry.calls.get()
            self.assertEqual((call.billing, call.cost), (billing, None))
            self.assertEqual(usage.committed(entry.provider), 0)

    def test_unpriced_model_is_refused_only_in_production(self):
        entry = self.entry(prices={"input_price": 1, "output_price": None})
        self.ask(entry)
        self.assertIsNone(Call.objects.get().cost)
        with override_settings(ENVIRONMENT="production"):
            with self.assertRaisesMessage(ProviderError, "unpriced"):
                self.ask(entry)
        self.assertEqual(self.send.call_count, 1)

    def test_connection_test_is_counted_and_obeys_the_limit(self):
        entry = self.entry()
        self.assertEqual(gateway.check_connection(entry), "")
        self.assertEqual(Call.objects.get().purpose, "test")
        self.assertEqual(usage.committed(entry.provider), 50)
        before = Provider.objects.get()
        self.assertTrue(before.test_ok)
        Provider.objects.update(monthly_limit=0)
        self.assertEqual(gateway.check_connection(entry), "spend_cap")
        after = Provider.objects.get()
        self.assertEqual((after.test_ok, after.test_error), (True, ""))

    def test_limit_never_moves_the_message_to_the_fallback(self):
        self.assertFalse(inference.TRY_FALLBACK & {"spend_cap", "unpriced"})


class UsagePageTests(Metered, TestCase):
    def setUp(self):
        super().setUp()
        Runtime.objects.create()
        self.client.force_login(self.owner)
        self.url = reverse("usage")

    def test_page_needs_login_and_starts_empty(self):
        self.assertIn("/login/", Client().get(self.url).headers["Location"])
        self.assertContains(self.client.get(self.url), "لا توجد نداءات في هذا الشهر")

    def test_totals_limit_and_unknown_costs(self):
        entry = self.entry(limit=2_000_000)
        self.outcome = Reply("ok", "m", 1_200_000, 300_000)
        self.ask(entry)
        self.outcome = ProviderError("timeout", lost=True)
        self.ask_and_ignore(entry)
        held = self.highest(entry)
        (item,) = usage.summary(*usage.month())
        self.assertEqual((item["charged"], item["held"]), (1_500_000 + held, held))
        self.assertEqual((item["percent"], item["reached"]), (75, False))
        row = item["rows"][0]
        self.assertEqual((row["calls"], row["failed"]), (2, 1))
        page = self.client.get(self.url)
        for text in ("1,200,000", "300,000", "محجوزة", "timeout", "ضاع الرد", "$2<"):
            self.assertContains(page, text)
        Provider.objects.update(monthly_limit=1_000_000)
        self.assertContains(self.client.get(self.url), "وصل الصرف إلى الحد")
        self.assertContains(self.client.get(reverse("portal")), "وصل إلى حد الصرف")

    def ask_and_ignore(self, entry):
        with self.assertRaises(ProviderError):
            self.ask(entry)

    def test_calls_without_a_price_are_flagged(self):
        self.ask(self.entry(prices={"input_price": None, "output_price": None}))
        self.assertContains(self.client.get(self.url), "1 نداء دون سعر")
        self.assertContains(self.client.get(reverse("portal")), "موديل دون سعر")

    def test_months_and_pages(self):
        entry = self.entry()
        Call.objects.bulk_create(
            Call(model=entry, purpose="chat", billing="api", cost=1, state="done")
            for _ in range(26)
        )
        start, _ = usage.month()
        page = self.client.get(self.url)
        self.assertContains(page, f"?month={start:%Y-%m}&page=2")
        self.assertNotContains(page, "الشهر التالي")
        old = start - timedelta(days=1)
        Call.objects.update(created_at=old)
        self.assertContains(self.client.get(self.url), "لا توجد نداءات")
        page = self.client.get(self.url, {"month": f"{old:%Y-%m}", "page": "2"})
        self.assertContains(page, "2 من 2")
        self.assertContains(page, "الشهر التالي")
        for bad in ("2099-01", "x", "2026-13", "9999-99"):
            with self.subTest(bad):
                page = self.client.get(self.url, {"month": bad}, follow=True)
                self.assertContains(page, "لا توجد نداءات")
