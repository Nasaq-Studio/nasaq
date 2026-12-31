"""Following a team from the studio, and showing its text safely."""

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from . import conversation, delegation, services
from .adapters import ProviderError
from .markup import render
from .models import Brief, Project
from .test_delegation import RunSetup


class MarkupTests(SimpleTestCase):
    def test_common_formatting(self):
        html = render(
            "# عنوان\n\nنص **مهم** و`code`\nسطر\n\n- one\n- two\n\n"
            "| أ | ب |\n|---|---|\n| 1 | 2 |\n\n```sh\nls <dir>\n```"
        )
        for part in (
            '<h3 dir="auto">عنوان</h3>',
            "<strong>مهم</strong>",
            "<code>code</code><br",
            "<li>one</li>",
            '<table dir="auto">',
            "<td>1</td>",
            "ls &lt;dir&gt;",
        ):
            with self.subTest(part):
                self.assertIn(part, html)

    def test_direction_is_set_once_and_line_breaks_work_in_tables(self):
        html = render("| أ |\n|---|\n| 1<br>2<BR/>3 `<br>` |\n\n- أ\n\n- ب\n\n> ج")
        self.assertEqual(html.count('dir="auto"'), 3)
        self.assertEqual(html.count("<br"), 2)
        self.assertIn("<code>&lt;br&gt;</code>", html)
        self.assertIn("&lt;br onclick=x&gt;", render("<br onclick=x>"))

    def test_nothing_active_gets_through(self):
        for text in (
            "<script>alert(1)</script>",
            "a <img src=x onerror=alert(1)> b",
            "<a href='https://evil.test'>x</a>",
            "[x](javascript:alert(1))",
            "[x](https://evil.test)",
            "![x](https://evil.test/p.png)",
            "<https://evil.test>",
            "[x][1]\n\n[1]: https://evil.test",
            "https://evil.test",
            '```"><script>x\n</script>\n```',
            "| <script> |\n|---|\n| <iframe src=x> |",
        ):
            with self.subTest(text):
                html = render(text)
                self.assertNotRegex(html, r"<(script|img|a|iframe)\b")
                self.assertNotRegex(html, r"<[^>]*(href|src|onerror)=")
                if "evil" in text:  # The owner still sees the address.
                    self.assertIn("evil.test", html)


class ProgressTests(RunSetup, TestCase):
    def setUp(self):
        super().setUp()
        self.enable(self.entry("Lead"), self.entry("One"), self.entry("Two"))

    def status(self, project=None):
        project = project or self.project
        url = reverse("studio-status", args=[project.pk])
        return self.client.get(url).json()["run"]

    def control(self, run, action, project=None):
        url = reverse("studio-team", args=[(project or self.project).pk])
        return self.client.post(url, {"run": run.pk, "action": action})

    def test_studio_follows_each_step_without_its_text(self):
        self.assertIsNone(self.status())
        run = self.begin()
        info = self.status()
        self.assertEqual((info["id"], info["state"]), (run.pk, "active"))
        self.assertEqual(
            [(s["kind"], s["agent"], s["state"]) for s in info["steps"]],
            [
                ("plan", "", "done"),
                ("work", "Agent 1", "pending"),
                ("work", "Agent 2", "pending"),
                ("combine", "", "pending"),
            ],
        )
        self.replies = ["SECRET GUIDE"]
        delegation.advance()
        info = self.status()
        self.assertEqual(info["steps"][1]["state"], "done")
        self.assertNotIn("SECRET", str(info))
        self.assertNotIn("Write the guide", str(info))
        self.assertIn("2 of 4", conversation.status_text(self.project, False))
        self.assertIn("Agent 2", conversation.status_text(self.project, True))
        self.finish("TESTS", "FINAL")
        self.assertEqual(self.status()["state"], "done")
        self.assertNotIn("steps", conversation.status_text(self.project, False))

    def test_cancel_and_continue(self):
        run = self.begin()
        self.assertEqual(
            self.control(run, "cancel").json()["run"]["state"], "cancelled"
        )
        response = self.control(run, "cancel")
        self.assertEqual(response.status_code, 409)
        self.assertTrue(response.json()["detail"])
        self.assertEqual(self.control(run, "continue").json()["run"]["state"], "active")
        self.finish("GUIDE", ProviderError("auth"))
        info = self.status()
        self.assertEqual((info["state"], info["error"]), ("failed", "auth"))
        self.control(run, "continue")
        self.assertEqual(self.status()["error"], "")
        self.finish("TESTS", "FINAL")
        self.assertEqual(self.status()["state"], "done")

    def test_only_this_projects_latest_run_can_be_controlled(self):
        run = self.begin()
        other = Project.objects.create(name="Other")
        self.assertIsNone(self.status(other))
        self.assertEqual(self.control(run, "cancel", other).status_code, 409)
        self.assertEqual(self.control(run, "delete").status_code, 409)
        url = reverse("studio-team", args=[self.project.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.client.logout()
        self.assertEqual(self.control(run, "cancel").status_code, 302)
        run.refresh_from_db()
        self.assertEqual(run.state, "active")

    def test_a_request_drafted_again_needs_no_attention(self):
        run = self.begin()
        self.control(run, "cancel")
        Brief.objects.filter(pk=run.brief_id).update(state=Brief.State.QUEUED)
        self.assertEqual(self.status()["state"], "done")

    def test_page_is_live_only_while_queued_and_formats_the_text(self):
        run = self.begin()
        url = reverse("detail", args=[run.brief_id])
        page = self.client.get(url)
        self.assertContains(page, "data-live")
        before = page.context["version"]
        self.assertEqual(self.client.get(url).context["version"], before)
        self.finish("**GUIDE** <b>x</b>", "TESTS", "# FINAL <script>")
        page = self.client.get(url)
        self.assertNotEqual(page.context["version"], before)
        self.assertNotContains(page, "data-live")
        self.assertContains(page, "<strong>GUIDE</strong> &lt;b&gt;x")
        self.assertContains(
            page, '<h3 dir="auto">FINAL &lt;script&gt;</h3>', html=False
        )
        self.assertContains(page, "# FINAL &lt;script&gt;</textarea>")

    def test_paused_worker_changes_the_page(self):
        run = self.begin()
        url = reverse("detail", args=[run.brief_id])
        before = self.client.get(url).context["version"]
        services.set_paused(True, self.owner)
        self.assertNotEqual(self.client.get(url).context["version"], before)
