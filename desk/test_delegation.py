"""Planning, running and combining the work of the owner's agents."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

from django.db import connection, connections
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from . import delegation, providers, services, team, usage
from .adapters import ProviderError, Reply
from .errors import Conflict
from .models import Brief, Call, Project, Run, Runtime, Step, Turn
from .test_team import TeamSetup

PRICE = {"input_price": 1_000_000, "output_price": 1_000_000}


def plan(*steps):
    rows = [{"agent": a, "task": t, "uses": u} for a, t, u in steps]
    return json.dumps({"steps": rows})


TWO = plan((1, "Write the guide", []), (2, "Write the tests", [1]))


class ParseTests(SimpleTestCase):
    def test_only_a_complete_plan_or_an_answer_is_accepted(self):
        members = ["writer", "tester"]
        for text, answer in (
            ('{"answer": " Hi "}', "Hi"),
            ('```json\n{"answer": "Hi"}\n```', "Hi"),
            ("I can't do that.", "I can't do that."),
            ("5", "5"),
        ):
            with self.subTest(text):
                self.assertEqual(delegation.parse(text, members, 3), (answer, None))
        self.assertEqual(
            delegation.parse(plan((2, " A ", []), (1, "B", [1, 1])), members, 2),
            (None, (("tester", "A", []), ("writer", "B", [1]))),
        )
        step = {"agent": 1, "task": "A", "uses": []}
        for data in (
            {},
            {"answer": ""},
            {"answer": "Hi", "steps": [step]},
            {"steps": []},
            {"steps": [step] * 3},
            {"steps": ["A"]},
            {"steps": [step | {"agent": 3}]},
            {"steps": [step | {"agent": 0}]},
            {"steps": [step | {"agent": True}]},
            {"steps": [step | {"agent": "admin"}]},
            {"steps": [step | {"task": " "}]},
            {"steps": [step | {"task": "x" * 2001}]},
            {"steps": [step | {"uses": [1]}]},
            {"steps": [step | {"uses": "1"}]},
        ):
            with (
                self.subTest(data),
                self.assertRaisesMessage(ProviderError, "bad_plan"),
            ):
                delegation.parse(json.dumps(data), members, 2)
        for text in ('{"steps": [', 'Here you go: {"steps": []}'):
            with (
                self.subTest(text),
                self.assertRaisesMessage(ProviderError, "bad_plan"),
            ):
                delegation.parse(text, members, 2)


class RunSetup(TeamSetup):
    def setUp(self):
        super().setUp()
        self.replies = []
        self.sent = []
        self.send.side_effect = self.answer
        self.project = Project.objects.create(name="P")

    def answer(self, request):
        self.sent.append(request)
        outcome = self.replies.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return Reply(outcome, "m", 100, 50)

    def enable(self, lead, *agents, **options):
        limits = {"max_steps": 3, "max_cost": 500_000} | options
        team.save_orchestrator(self.owner, primary=lead, enabled=True, **limits)
        return [
            self.agent(entry, name=f"Agent {number}", enabled=True)
            for number, entry in enumerate(agents, 1)
        ]

    def say(self, text="Write a guide and tests", **data):
        return self.client.post(
            reverse("studio-reply", args=[self.project.pk]),
            {"message": text, "language": "en", "request_id": uuid4()} | data,
        )

    def begin(self, reply=TWO):
        self.replies = [reply]
        response = self.say()
        self.assertEqual(response.status_code, 200, response.content)
        return Run.objects.first()

    def finish(self, *replies):
        self.replies = list(replies)
        while delegation.advance():
            pass

    def states(self, run):
        return [step.state for step in run.steps.all()]

    def seen(self, index=-1):
        request = self.sent[index]
        return request.system + json.dumps(request.messages, ensure_ascii=False)


class DelegationTests(RunSetup, TestCase):
    def test_a_short_answer_takes_one_call_and_no_run(self):
        self.enable(self.entry("Lead"), self.entry("One"))
        for reply in ('{"answer": "Hello"}', "Hello"):
            self.replies = [reply]
            data = self.say("Hi").json()
            self.assertEqual((data["reply"], data["kind"]), ("Hello", "chat"))
            self.assertEqual(data["source"], "Lead · m")
        self.assertEqual(len(self.sent), 2)
        self.assertFalse(Run.objects.exists() or Brief.objects.exists())

    def test_two_agents_work_and_the_result_waits_for_review(self):
        self.enable(self.entry("Lead"), self.entry("One"), self.entry("Two"))
        run = self.begin()
        turn = Turn.objects.get()
        self.assertEqual((turn.kind, turn.brief), ("team", run.brief))
        self.assertIn("Agent 1, then Agent 2", turn.reply)
        self.assertEqual(len(self.sent), 1)
        self.finish("GUIDE", "TESTS", "FINAL")
        self.assertIn("Write the guide", self.seen(1))
        self.assertNotIn("GUIDE", self.seen(1))
        self.assertIn("Write the tests", self.seen(2))
        self.assertIn("GUIDE", self.seen(2))
        for text in ("GUIDE", "TESTS", "Write a guide and tests"):
            self.assertIn(text, self.seen(3))
        run.refresh_from_db()
        self.assertEqual((run.state, run.brief.state), ("done", "review"))
        self.assertEqual(run.brief.drafts.get().body, "FINAL")
        self.assertEqual(
            [step.source for step in run.steps.all()],
            ["Lead · m", "One · m", "Two · m", "Lead · m"],
        )
        calls = Call.objects.filter(step__run=run).order_by("pk")
        self.assertEqual(
            [call.purpose for call in calls], ["plan", "agent", "agent", "combine"]
        )

    def test_one_step_needs_no_combining(self):
        self.enable(self.entry("Lead"), self.entry("One"))
        run = self.begin(plan((1, "Write", [])))
        self.finish("ONLY")
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(run.brief.drafts.get().body, "ONLY")

    def test_a_bad_plan_saves_nothing(self):
        self.enable(self.entry("Lead"), self.entry("One"), max_steps=1)
        for reply in (plan((9, "x", [])), TWO, '{"steps": ['):
            self.replies = [reply]
            response = self.say()
            self.assertEqual(
                (response.status_code, response.json()), (503, {"error": "bad_plan"})
            )
        self.assertFalse(
            Run.objects.exists() or Turn.objects.exists() or Brief.objects.exists()
        )

    def test_only_available_agents_are_offered(self):
        lead = self.entry("Lead", notes=True)
        self.enable(lead, self.entry("Allowed", notes=True), self.entry("Denied"))
        off = self.agent(lead, name="Agent off")
        self.replies = ['{"answer": "Hi"}']
        self.say()
        self.assertIn("Agent 1", self.seen())
        self.assertNotIn("Agent 2", self.seen())
        self.assertNotIn(off.name, self.seen())

    def test_a_chosen_model_and_the_draft_command_skip_the_team(self):
        one = self.entry("One")
        self.enable(self.entry("Lead"), one)
        providers.set_route(self.owner, "draft", one)
        self.replies = ["Direct", "Draft text"]
        self.assertEqual(self.say(model=one.pk).json()["source"], "One · m")
        self.assertEqual(self.say("Draft a guide").json()["kind"], "draft")
        self.assertNotIn('"steps"', self.seen(0) + self.seen(1))

    def test_studio_shows_the_orchestrator_as_the_chat_model(self):
        self.enable(self.entry("Lead"))
        status = reverse("studio-status", args=[self.project.pk])
        self.assertContains(self.client.get("/"), '<option value="">Orchestrator')
        chosen = self.client.get(status).json()["defaults"]
        self.assertEqual(chosen["chat"]["title"], "Lead · m")

    def test_failure_keeps_results_and_continue_repeats_only_the_rest(self):
        self.enable(self.entry("Lead"), self.entry("One"), self.entry("Two"))
        run = self.begin()
        with self.assertLogs("desk.delegation", level="ERROR") as logs:
            self.finish("GUIDE", ProviderError("auth"))
        self.assertNotIn("Write", "".join(logs.output))
        run.refresh_from_db()
        self.assertEqual((run.state, run.brief.state), ("failed", "failed"))
        self.assertEqual(self.states(run), ["done", "done", "failed", "pending"])
        page = self.client.get(reverse("detail", args=[run.brief_id]))
        self.assertContains(page, "GUIDE")
        self.assertContains(page, "رفض البروفايدر المفتاح")
        self.client.post(reverse("team-control", args=[run.pk]), {"action": "continue"})
        self.finish("TESTS", "FINAL")
        run.refresh_from_db()
        self.assertEqual((run.state, len(self.sent)), ("done", 5))

    def test_fallback_runs_once_for_an_outage(self):
        lead, one, spare = (self.entry(name) for name in ("Lead", "One", "Spare"))
        (agent,) = self.enable(lead, one)
        values = {"name": "A", "summary": "s", "instructions": "i"}
        team.save_agent(self.owner, agent.pk, primary=one, fallback=spare, **values)
        run = self.begin(plan((1, "Write", [])))
        self.finish(ProviderError("unavailable"), "TEXT")
        step = run.steps.get(kind="work")
        self.assertEqual((step.source, step.fallback), ("Spare · m", True))
        self.assertEqual(step.calls.count(), 2)

    def test_busy_model_is_tried_again_later(self):
        self.enable(self.entry("Lead"), self.entry("One"))
        run = self.begin(plan((1, "Write", [])))
        self.replies = [ProviderError("busy")]
        self.assertFalse(delegation.advance())
        self.assertEqual(self.states(run), ["done", "pending"])
        self.finish("TEXT")
        self.assertEqual(run.brief.drafts.get().body, "TEXT")

    def test_a_stopped_worker_never_repeats_a_call_by_itself(self):
        self.enable(self.entry("Lead"), self.entry("One"))
        run = self.begin(plan((1, "Write", [])))
        _, step = delegation._claim()
        self.assertFalse(delegation.advance())  # The call may still be running.
        self.assertTrue(services.worker_online())
        with self.assertRaises(Conflict):
            delegation.cancel(run.pk, self.owner)
            delegation.resume(run.pk, self.owner)
        Run.objects.update(state="active")
        Brief.objects.update(state="queued")
        old = timezone.now() - delegation.LEASE - timedelta(seconds=1)
        Step.objects.filter(pk=step.pk).update(started_at=old)
        with self.assertLogs("desk.delegation", level="ERROR"):
            self.finish()
        run.refresh_from_db()
        self.assertEqual((run.state, self.states(run)), ("failed", ["done", "lost"]))
        self.assertEqual(len(self.sent), 1)
        delegation._store(step, delegation.Outcome("LATE", "x"), "")
        self.assertFalse(run.brief.drafts.exists())
        delegation.resume(run.pk, self.owner)
        self.finish("TEXT")
        self.assertEqual(run.brief.drafts.get().body, "TEXT")

    def test_cancel_stops_before_the_next_step(self):
        self.enable(self.entry("Lead"), self.entry("One"), self.entry("Two"))
        run = self.begin()
        _, step = delegation._claim()
        url = reverse("team-control", args=[run.pk])
        self.client.post(url, {"action": "cancel"})
        delegation._store(step, delegation.Outcome("GUIDE", "One · m"), "")
        self.finish()
        run.refresh_from_db()
        self.assertEqual((run.state, len(self.sent)), ("cancelled", 1))
        self.assertEqual(self.states(run), ["done", "done", "pending", "pending"])
        self.assertEqual(self.client.post(url, {"action": "x"}).status_code, 400)

    def test_pause_and_the_main_switch_stop_the_work(self):
        self.enable(self.entry("Lead"), self.entry("One"))
        run = self.begin(plan((1, "Write", [])))
        services.set_paused(True, self.owner)
        self.assertFalse(delegation.advance())
        services.set_paused(False, self.owner)
        lead = team.orchestrator()
        team.save_orchestrator(
            self.owner, primary=lead.primary, max_steps=3, max_cost=1, enabled=False
        )
        with self.assertLogs("desk.delegation", level="ERROR"):
            self.finish()
        self.assertEqual(run.steps.last().error, "off")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.say("Hi").json(), {"error": "unrouted"})

    def test_deadline_counts_from_the_first_step(self):
        self.enable(self.entry("Lead"), self.entry("One"), self.entry("Two"))
        run = self.begin()
        self.assertIsNone(run.started_at)
        self.replies = ["GUIDE"]
        delegation.advance()
        Run.objects.update(
            started_at=timezone.now() - delegation.DEADLINE - timedelta(seconds=1)
        )
        with self.assertLogs("desk.delegation", level="ERROR"):
            self.finish()
        self.assertEqual(run.steps.get(position=2).error, "deadline")

    def test_later_edits_do_not_change_the_instructions_of_a_run(self):
        one = self.entry("One")
        (agent,) = self.enable(self.entry("Lead"), one)
        self.begin(plan((1, "Write", [])))
        values = {"name": "A", "summary": "s", "instructions": "NewRole"}
        team.save_agent(self.owner, agent.pk, primary=one, **values)
        self.finish("TEXT")
        self.assertIn("RoleText", self.seen())
        self.assertNotIn("NewRole", self.seen())

    def test_only_one_run_per_project_and_chat_goes_on(self):
        self.enable(self.entry("Lead"), self.entry("One"))
        self.begin(plan((1, "Write", [])))
        self.replies = ["Still working"]
        self.assertEqual(self.say("Hi").json()["reply"], "Still working")
        self.assertIn("already working", self.seen())
        self.assertNotIn("Agent 1", self.sent[-1].system)
        brief = Brief.objects.create(
            project=self.project, reference="R", service="docs", body="b"
        )
        with self.assertRaises(Conflict):
            team.new_run(brief, self.project, team.orchestrator())


class RunLimitTests(RunSetup, TestCase):
    def priced(self, name):
        entry = self.entry(name)
        return providers.save_model(
            entry.provider_id, self.owner, "m", max_output=1000, **PRICE
        )

    def test_a_request_stops_before_it_passes_its_cost_limit(self):
        lead, one = self.priced("Lead"), self.priced("One")
        self.enable(lead, one, one, max_cost=6000)
        run = self.begin()
        self.assertEqual(usage.run_cost(run), 150)
        # The rest of the limit is less than the highest cost of one more call.
        Run.objects.update(max_cost=1200)
        with self.assertLogs("desk.delegation", level="ERROR"):
            self.finish("GUIDE", "TESTS")
        self.assertEqual(run.steps.get(position=1).error, "run_cap")
        self.assertEqual(len(self.sent), 1)
        self.assertLessEqual(usage.run_cost(run), 1200)
        delegation.resume(run.pk, self.owner)  # Uses the owner's current limit.
        self.finish("GUIDE", "TESTS", "FINAL")
        run.refresh_from_db()
        self.assertEqual((run.state, usage.run_cost(run)), ("done", 600))

    def test_planning_obeys_the_limit_too(self):
        self.enable(self.priced("Lead"), self.priced("One"), max_cost=100)
        self.assertEqual(self.say().json(), {"error": "run_cap"})
        self.assertFalse(self.sent)

    def test_long_results_are_refused_and_not_cut(self):
        self.enable(self.entry("Lead"), self.entry("One"))
        run = self.begin(plan((1, "Write", [])))
        with self.assertLogs("desk.delegation", level="ERROR"):
            self.finish("x" * (delegation.MAX_TEXT + 1))
        self.assertEqual(run.steps.last().error, "too_long")
        self.assertFalse(run.brief.drafts.exists())


class RunPrivacyTests(RunSetup, TestCase):
    def note(self, body="PrivateNote"):
        self.project.refresh_from_db()
        services.update_memory(self.project.pk, self.owner, body=body, source="s")
        self.project.refresh_from_db()

    def test_notes_reach_everyone_or_nobody(self):
        self.note()
        lead, one = self.entry("Lead", notes=True), self.entry("One", notes=True)
        self.enable(lead, one)
        run = self.begin(plan((1, "Write", [])))
        self.finish("TEXT")
        self.assertIn("PrivateNote", self.seen(0))
        self.assertIn("PrivateNote", self.seen(1))
        self.assertEqual(run.brief.drafts.get().evidence.count(), 1)
        self.assertTrue(Turn.objects.get().shared_notes)
        providers.update(lead.provider_id, self.owner, share_notes=False)
        run = self.begin(plan((1, "Write", [])))
        self.finish("TEXT")
        self.assertNotIn("PrivateNote", self.seen(2) + self.seen(3))
        self.assertFalse(run.brief.drafts.get().evidence.exists())

    def test_access_removed_during_the_work_stops_it(self):
        self.note()
        lead, one = self.entry("Lead", notes=True), self.entry("One", notes=True)
        self.enable(lead, one)
        run = self.begin(plan((1, "Write", [])))
        for provider in (lead.provider_id, one.provider_id):
            # Even if the orchestrator loses access too: the plan may quote notes.
            providers.update(provider, self.owner, share_notes=False)
        with self.assertLogs("desk.delegation", level="ERROR"):
            self.finish("TEXT")
        self.assertEqual(run.steps.last().error, "blocked")
        self.assertEqual(len(self.sent), 1)

    def test_local_work_never_moves_to_an_outside_model(self):
        lead, one = self.entry("Lead", local=True), self.entry("One", local=True)
        outside = self.entry("Outside")
        (agent,) = self.enable(lead, one)
        run = self.begin(plan((1, "Write", [])))
        values = {"name": "A", "summary": "s", "instructions": "i"}
        team.save_agent(self.owner, agent.pk, primary=one, fallback=outside, **values)
        with self.assertLogs("desk.delegation", level="ERROR"):
            self.finish(ProviderError("unavailable"), "LEAK")
        self.assertEqual(run.steps.last().error, "unavailable")
        self.assertTrue(Turn.objects.get().on_device)

    def test_a_changed_note_stops_the_work_and_restart_plans_again(self):
        lead, one = self.entry("Lead", notes=True), self.entry("One", notes=True)
        self.enable(lead, one)
        run = self.begin(plan((1, "OldTask", [])))
        self.note()
        with self.assertLogs("desk.delegation", level="ERROR"):
            self.finish("TEXT")
        self.assertEqual(run.steps.last().error, "stale")
        with self.assertRaises(Conflict):
            delegation.resume(run.pk, self.owner)
        services.review(run.brief_id, None, "refresh", self.owner)
        self.finish(plan((1, "NewTask", [])), "SECOND")
        self.assertIn("PrivateNote", self.seen(-2))
        self.assertIn("NewTask", self.seen())
        self.assertNotIn("OldTask", self.seen())
        latest = run.brief.runs.first()
        self.assertNotEqual(latest, run)
        self.assertEqual((latest.state, latest.brief.state), ("done", "review"))
        self.assertEqual(run.brief.drafts.get().body, "SECOND")

    def test_restart_without_the_orchestrator_uses_the_draft_model(self):
        lead = self.entry("Lead")
        self.enable(lead, self.entry("One"))
        run = self.begin(plan((1, "Write", [])))
        delegation.cancel(run.pk, self.owner)
        team.save_orchestrator(self.owner, primary=lead, max_steps=3, max_cost=1)
        providers.set_route(self.owner, "draft", self.entry("Drafts"))
        services.review(run.brief_id, None, "refresh", self.owner)
        self.replies = ["DRAFT"]
        self.assertTrue(services.step())
        self.assertEqual(run.brief.drafts.get().body, "DRAFT")
        self.assertEqual(run.brief.runs.count(), 1)


class ConcurrentRunTests(RunSetup, TransactionTestCase):
    def test_two_workers_send_each_step_once(self):
        self.enable(self.entry("Lead"), self.entry("One"))
        run = self.begin(plan((1, "Write", [])))
        barrier = Barrier(2, timeout=10)

        def slow(request):
            self.assertFalse(connection.in_atomic_block)
            self.sent.append(request)
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_sleep(0.3)")
            return Reply("TEXT", "m", 1, 1)

        self.send.side_effect = slow

        def work(_):
            try:
                barrier.wait()
                return delegation.advance()
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(work, range(2)), [True, False])
        self.assertEqual(len(self.sent), 2)  # The plan and one step.
        run.refresh_from_db()
        self.assertEqual(run.state, "done")
        self.assertTrue(Runtime.objects.get().heartbeat)
