"""The appearance: who may paint, what is kept, and when the photo is gone."""

import struct
from unittest.mock import Mock, patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from . import gateway, looks, providers
from .adapters import Drawing, ProviderError, SubscriptionAdapter
from .errors import Conflict
from .models import Call, Event, Look
from .test_adapters import server
from .test_signin import sign_in
from .test_team import TeamSetup

WEBP = b"RIFF\x04\x00\x00\x00WEBPphoto"
PNG = b"\x89PNG\r\n\x1a\ndrawing"
SHAPE = struct.pack("<6f", 0, 1, -2, 0.5, 0, 0)


def upload(data=WEBP, name="a.webp"):
    return SimpleUploadedFile(name, data)


class LookSetup(TeamSetup):
    def setUp(self):
        super().setUp()
        sign_in(self.client, self.owner)
        row = providers.create(self.owner, "Codex", "codex_cli")
        providers.set_enabled(row.pk, self.owner, True)
        self.codex = providers.save_model(row.pk, self.owner, "gpt-x", enabled=True)
        self.draw = Mock(return_value=Drawing(PNG, 47_000, 1_400))
        adapter = Mock(generate=self.send, draw=self.draw)
        self.enterContext(patch("desk.gateway.adapter_for", return_value=adapter))

    def ask(self, **changes):
        data = {"base": "suit-3", "entry": self.codex}
        data |= {"photo": upload(), "close": upload()}
        return looks.request(self.owner, **(data | changes))

    def paint(self):
        look = self.ask()
        for part in looks.PARTS:
            looks.advance(part)
        look.refresh_from_db()
        return look

    def fitted(self, look, **changes):
        data = {"head": upload(), "body": upload(), "portrait": upload()}
        data["shape"] = upload(SHAPE, "shape.bin")
        return self.client.post(reverse("look-fitted", args=[look.pk]), data | changes)


class PaintingTests(LookSetup, TestCase):
    def test_photo_to_worn_look(self):
        look = self.paint()
        self.assertEqual((look.state, bytes(look.head)), ("fitting", PNG))
        photos = [call.args[0].images for call in self.draw.call_args_list]
        self.assertEqual([images[0] for images in photos], [WEBP, WEBP])
        self.assertTrue(all(images[1].startswith(b"RIFF") for images in photos))
        calls = Call.objects.filter(purpose="look", state="done")
        self.assertEqual({c.billing for c in calls}, {"subscription"})
        self.assertEqual(calls.count(), 2)

        answer = self.fitted(look)
        self.assertEqual(answer.status_code, 200)
        look.refresh_from_db()
        self.assertTrue(look.active)
        self.assertEqual((look.photo, look.close), (None, None))
        self.assertEqual(
            answer.json()["files"]["shape"],
            reverse("look-file", args=[look.pk, "shape"]),
        )
        file = self.client.get(reverse("look-file", args=[look.pk, "head"]))
        self.assertEqual(file["Content-Type"], "image/webp")
        self.assertIn("private", file["Cache-Control"])
        gone = self.client.get(reverse("look-file", args=[look.pk, "close"]))
        self.assertEqual(gone.status_code, 404)
        self.assertEqual(self.fitted(look).status_code, 409)

    def test_a_failure_keeps_the_finished_part_and_can_be_retried(self):
        look = self.ask()
        looks.advance("body")
        self.draw.side_effect = ProviderError("no_image")
        looks.advance("head")
        look.refresh_from_db()
        self.assertEqual((look.state, look.error), ("failed", "no_image"))
        self.draw.side_effect = None
        self.assertFalse(looks.advance("head"))
        looks.retry(look.pk)
        looks.advance("head")
        look.refresh_from_db()
        self.assertEqual(look.state, "fitting")
        self.assertEqual(self.draw.call_count, 3)

    def test_a_drawing_that_does_not_fit_is_painted_again(self):
        look = self.paint()
        url = reverse("look-fitted", args=[look.pk])
        self.client.post(url, {"error": "1"})
        look.refresh_from_db()
        self.assertEqual((look.state, look.error), ("failed", "no_fit"))
        looks.retry(look.pk)
        look.refresh_from_db()
        self.assertEqual((look.head, bytes(look.body)), (None, PNG))

    def test_removed_while_painting(self):
        look = self.ask()

        def removed(request):
            looks.remove(look.pk, self.owner)
            return Drawing(PNG)

        self.draw.side_effect = removed
        self.assertTrue(looks.advance("head"))
        self.assertFalse(Look.objects.exists())

    def test_invalid_results_are_refused(self):
        look = self.paint()
        for changes in (
            {"head": upload(b"<svg>")},
            {"portrait": ""},
            {"shape": upload(SHAPE[:-1])},
            {"shape": upload(struct.pack("<3f", float("nan"), 0, 0))},
            {"shape": upload(struct.pack("<3f", 500, 0, 0))},
        ):
            with self.subTest(changes):
                self.assertEqual(self.fitted(look, **changes).status_code, 409)
        look.refresh_from_db()
        self.assertEqual((look.state, bytes(look.photo)), ("fitting", WEBP))

    def test_requests_that_cannot_start(self):
        text = self.entry("Claude")
        for changes in (
            {"base": "../secret"},
            {"entry": None},
            {"entry": text},
            {"photo": None},
            {"photo": upload(b"GIF89a")},
            {"close": upload(b"")},
        ):
            with self.subTest(changes), self.assertRaises(Conflict):
                self.ask(**changes)
        self.ask()
        with self.assertRaises(Conflict):
            self.ask()
        self.draw.assert_not_called()

    def test_disabled_model_stops_it(self):
        look = self.ask()
        providers.set_enabled(self.codex.provider_id, self.owner, False)
        looks.advance("head")
        look.refresh_from_db()
        self.assertEqual(look.state, "failed")
        self.draw.assert_not_called()

    def test_the_price_is_reserved_within_the_limit(self):
        row = providers.create(
            self.owner,
            "OpenAI",
            "openai_compatible",
            base_url="https://api.openai.com/v1",
            key="sk-test-key-123456",
        )
        providers.set_enabled(row.pk, self.owner, True)
        entry = providers.save_model(
            row.pk,
            self.owner,
            "gpt-image-x",
            enabled=True,
            input_price=8_000_000,
            output_price=30_000_000,
        )
        self.assertIn(entry, looks.models())
        self.assertNotIn(entry, providers.usable_models())
        gateway.draw(entry, "p", (WEBP, WEBP))
        call = Call.objects.get(model=entry)
        self.assertGreater(call.reserved_cost, 300_000)
        self.assertEqual(call.cost, 47_000 * 8 + 1_400 * 30)
        row.monthly_limit = 500_000
        row.save()
        with self.assertRaises(ProviderError) as caught:
            gateway.draw(entry, "p", (WEBP, WEBP))
        self.assertEqual(caught.exception.code, "spend_cap")


class ScreenTests(LookSetup, TestCase):
    def test_gallery(self):
        page = self.client.get(reverse("look"))
        for key in looks.GALLERY:
            self.assertContains(page, looks.files(key)["portrait"])
            names = {"figure.fbx", "normal.webp", "portrait.webp", "body.webp"}
            names |= {"head.webp"} | (
                {"hair.webp"} if looks.GALLERY[key].hair else set()
            )
            found = {path.name for path in (looks.FIGURES / key).iterdir()}
            self.assertEqual(found, names, key)
        self.assertEqual(looks.describe(None), looks.files(looks.DEFAULT))
        self.client.post(reverse("look"), {"action": "choose", "base": "suit-1"})
        self.client.post(reverse("look"), {"action": "choose", "base": "suit-2"})
        self.client.post(reverse("look"), {"action": "choose", "base": "suit-1"})
        self.assertEqual(looks.current().base, "suit-1")
        self.assertEqual(Look.objects.count(), 2)
        live = self.client.get(reverse("live")).json()["look"]
        self.assertEqual(live["files"], looks.files("suit-1"))
        self.assertEqual(Event.objects.filter(kind="look_worn").count(), 3)

    def test_photo_form(self):
        data = {"action": "create", "base": "suit-3", "entry": self.codex.pk}
        data |= {"photo": upload(), "close": upload()}
        self.client.post(reverse("look"), data)
        self.assertFalse(Look.objects.exists(), "It is not said to be the owner")
        data |= {"photo": upload(), "close": upload(), "mine": "yes"}
        page = self.client.post(reverse("look"), data, follow=True)
        look = Look.objects.get()
        self.assertContains(page, f'data-version="{look.pk}-drawing"')
        making = self.client.get(reverse("live")).json()["look"]["making"]
        self.assertEqual((making["id"], making["state"]), (look.pk, "drawing"))
        self.client.post(reverse("look"), {"action": "remove", "look": look.pk})
        self.assertFalse(Look.objects.exists())

    def test_without_codex_it_offers_both_ways(self):
        providers.set_enabled(self.codex.provider_id, self.owner, False)
        page = self.client.get(reverse("look"))
        url = reverse("provider", args=[self.codex.provider_id])
        self.assertContains(page, f'class="button" href="{url}"')
        self.codex.delete()
        page = self.client.get(reverse("look"))
        self.assertContains(page, "kind=codex_cli")
        self.assertContains(page, "kind=openai_compatible")
        self.assertNotContains(page, "photoForm")

    def test_pages_may_only_talk_to_this_app(self):
        policy = self.client.get(reverse("look")).headers["Content-Security-Policy"]
        self.assertIn("connect-src 'self' blob: data:;", policy)

    def test_unknown_requests(self):
        for data in ({}, {"action": "wear"}, {"action": "wear", "look": "x"}):
            self.assertEqual(self.client.post(reverse("look"), data).status_code, 400)
        for part in ("photo", "state"):
            url = reverse("look-file", args=[1, part])
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_strangers_see_nothing(self):
        look = self.paint()
        self.client.logout()
        for part in ("close", "head"):
            answer = self.client.get(reverse("look-file", args=[look.pk, part]))
            self.assertEqual(answer.status_code, 302)
        self.assertEqual(self.fitted(look).status_code, 302)


class DrawingAdapterTests(TestCase):
    def test_subscription(self):
        from .adapters import DrawRequest

        request = DrawRequest("paint", (WEBP, PNG), "gpt-x", 5)
        body = {"image": "iVBORw0KGgo=", "input_tokens": 9, "output_tokens": 2}
        with server(body=body) as (url, seen):
            reply = SubscriptionAdapter("codex_cli", url, "t").draw(request)
        self.assertEqual((reply.data, reply.input_tokens), (PNG[:8], 9))
        self.assertEqual((seen[0][0], len(seen[0][2]["images"])), ("/draw", 2))
        for body in ({"error": "no_image"}, {"image": "bm90IGE="}, {}):
            with (
                self.subTest(body),
                server(body=body) as (url, _),
                self.assertRaises(ProviderError) as caught,
            ):
                SubscriptionAdapter("codex_cli", url, "t").draw(request)
            self.assertEqual(caught.exception.code, "no_image")

    def test_api(self):
        from .adapters import DrawRequest, OpenAICompatibleAdapter

        request = DrawRequest("paint", (WEBP, PNG), "gpt-image-x", 5)
        adapter = OpenAICompatibleAdapter("k", "http://localhost/v1")
        answer = Mock(status_code=200, headers={})
        good = (
            b'{"data":[{"b64_json":"iVBORw0KGgo="}],'
            b'"usage":{"input_tokens":5,"output_tokens":6}}'
        )
        with patch.object(adapter, "_exchange", return_value=(answer, good)) as sent:
            reply = adapter.draw(request)
        self.assertEqual((reply.data, reply.output_tokens), (PNG[:8], 6))
        self.assertEqual(sent.call_args.args[:2], ("POST", "/images/edits"))
        names = [(name, file[2]) for name, file in sent.call_args.kwargs["files"]]
        self.assertEqual(names, [("image[]", "image/webp"), ("image[]", "image/png")])
        for bad in (b"{}", b'{"data":[]}', b'{"data":[{"url":"x"}]}'):
            with (
                self.subTest(bad),
                patch.object(adapter, "_exchange", return_value=(answer, bad)),
                self.assertRaises(ProviderError) as caught,
            ):
                adapter.draw(request)
            self.assertEqual(
                (caught.exception.code, caught.exception.lost), ("no_image", True)
            )
