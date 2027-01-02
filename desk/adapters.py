"""One interface for every provider. Replies are plain text and errors are codes."""

import base64
import binascii
import io
import json
import re
import unicodedata
import wave
from dataclasses import dataclass
from time import monotonic
from urllib.parse import urlsplit
from xml.sax.saxutils import escape, quoteattr

import anthropic
import httpx2
import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPSConnection
from urllib3.connectionpool import HTTPSConnectionPool
from urllib3.exceptions import HTTPError, NewConnectionError, ReadTimeoutError

from .providers import is_local, is_public_address

ANTHROPIC_URL = "https://api.anthropic.com"
GEMINI_URL = "https://generativelanguage.googleapis.com"
CONNECT_TIMEOUT = 5
MAX_BODY = 2_000_000
MAX_DRAWING = 20_000_000
STATUS_CODES = {
    401: "auth",
    402: "quota",
    403: "auth",
    408: "timeout",
    429: "rate_limited",
    504: "timeout",
}


@dataclass(frozen=True)
class Request:
    system: str
    messages: list
    model: str
    max_output_tokens: int
    timeout: float = 60


@dataclass(frozen=True)
class Reply:
    text: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    request_id: str = ""
    call_id: int | None = None  # Our own usage record, added by the gateway.


@dataclass(frozen=True)
class SpeechRequest:
    """One short phrase for one voice. `speed` is a percentage."""

    text: str
    voice: str
    speed: int = 0
    timeout: float = 15

    @property
    def body(self):
        # XML has no form for control characters, even escaped ones.
        text = "".join(
            c if unicodedata.category(c)[0] != "C" else " " for c in self.text
        )
        text = escape(text)
        if self.speed:
            text = f'<prosody rate="{self.speed:+d}%">{text}</prosody>'
        return text

    @property
    def characters(self):
        """What Azure bills: everything inside the voice tag. CJK counts twice."""
        return len(self.body) + len(
            re.findall(r"[\u3400-\u9fff\uf900-\ufaff]", self.body)
        )


@dataclass(frozen=True)
class Audio:
    data: bytes  # A WAV file.
    input_tokens: int  # Billed characters.
    output_tokens: int = 0
    request_id: str = ""
    call_id: int | None = None


@dataclass(frozen=True)
class DrawRequest:
    """Change one picture with the help of the others, in the order of the prompt."""

    prompt: str
    images: tuple
    model: str
    timeout: float = 300


@dataclass(frozen=True)
class Drawing:
    data: bytes
    input_tokens: int | None = None
    output_tokens: int | None = None
    request_id: str = ""
    call_id: int | None = None


PICTURES = {b"\x89PNG": "png", b"\xff\xd8\xff": "jpeg", b"RIFF": "webp"}


def picture_type(data):
    """`png`, `jpeg`, `webp`, or nothing for any other content."""
    return next((kind for mark, kind in PICTURES.items() if data.startswith(mark)), "")


def _picture(text):
    try:
        data = base64.b64decode(text, validate=True)
    except (TypeError, ValueError, binascii.Error):
        data = b""
    if not picture_type(data):
        raise ProviderError("no_image", lost=True)
    return data


class ProviderError(Exception):
    """`code` is safe to show and store. The message never holds provider output."""

    def __init__(self, code, *, lost=False, reply=None):
        super().__init__(code)
        self.code = code
        self.lost = lost  # The provider may have done, and billed, the work.
        self.reply = reply  # Usage of a refused or cut-off answer.


def _status_error(status):
    if status >= 500:
        # A gateway can give up while the provider still finishes, and bills, the work.
        lost = status in (502, 504, 524)
        return ProviderError(STATUS_CODES.get(status, "unavailable"), lost=lost)
    return ProviderError(STATUS_CODES.get(status, "invalid_request"))


def _finish(reply, outcome):
    """Accept complete text only."""
    text = re.sub(r"<think>.*?</think>", "", reply.text, flags=re.S).strip()
    if outcome == "done" and (not text or "<think>" in text):
        outcome = "incomplete"
    if outcome != "done":
        raise ProviderError(outcome, reply=reply)
    return Reply(
        text, reply.model, reply.input_tokens, reply.output_tokens, reply.request_id
    )


class AnthropicAdapter:
    def __init__(self, key, base_url=ANTHROPIC_URL):
        # No retries: a retry can bill twice and outlive the caller's timeout.
        # No environment proxies, credentials or redirects for the owner's key.
        self.client = anthropic.Anthropic(
            api_key=key,
            base_url=base_url,
            max_retries=0,
            http_client=anthropic.DefaultHttpxClient(
                trust_env=False, follow_redirects=False
            ),
        )

    def _call(self, method, timeout, **options):
        limit = anthropic.Timeout(timeout, connect=CONNECT_TIMEOUT)
        try:
            return method(timeout=limit, **options)
        except anthropic.APIStatusError as exc:
            raise _status_error(exc.status_code) from None
        except anthropic.APIConnectionError as exc:
            unsent = isinstance(
                exc.__cause__, (httpx2.ConnectError, httpx2.ConnectTimeout)
            )
            timed_out = isinstance(exc, anthropic.APITimeoutError)
            raise ProviderError(
                "timeout" if timed_out else "unavailable", lost=not unsent
            ) from None
        except (anthropic.AnthropicError, ValueError):
            raise ProviderError("incomplete", lost=True) from None

    def list_models(self):
        page = self._call(self.client.models.list, 15, limit=1000)
        return sorted(item.id for item in page.data)

    def generate(self, request):
        # Current Claude models reject temperature and other sampling options.
        message = self._call(
            self.client.messages.create,
            request.timeout,
            model=request.model,
            max_tokens=request.max_output_tokens,
            system=request.system,
            messages=request.messages,
        )
        usage = message.usage
        reply = Reply(
            "".join(block.text for block in message.content if block.type == "text"),
            message.model,
            usage.input_tokens
            + (usage.cache_creation_input_tokens or 0)
            + (usage.cache_read_input_tokens or 0),
            usage.output_tokens,
            message._request_id or "",
        )
        outcomes = {"end_turn": "done", "stop_sequence": "done", "refusal": "refused"}
        return _finish(reply, outcomes.get(message.stop_reason, "incomplete"))


class _PublicConnection(HTTPSConnection):
    """Drop a public name that resolved to a private address before sending data."""

    def _new_conn(self):
        sock = super()._new_conn()
        if not is_public_address(sock.getpeername()[0]):
            sock.close()
            raise NewConnectionError(self, "Private address refused")
        return sock


class _PublicPool(HTTPSConnectionPool):
    ConnectionCls = _PublicConnection


class _PublicAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {"https": _PublicPool}


def _count(value):
    return value if type(value) is int and value >= 0 else None


class HttpAdapter:
    """One address and its key. Redirects, proxies and private answers are refused."""

    def __init__(self, key, base_url):
        self.base_url = base_url
        self.headers = {"Accept-Encoding": "identity"}
        if key:
            self.headers["Authorization"] = f"Bearer {key}"

    def _session(self):
        session = requests.Session()
        session.trust_env = False  # Ignore proxies and .netrc credentials.
        if not is_local(self.base_url):
            session.adapters.clear()
            session.mount("https://", _PublicAdapter())
        return session

    def _exchange(self, method, path, timeout, limit=MAX_BODY, **content):
        """Send one request and return the response with its whole body."""
        deadline = monotonic() + timeout
        try:
            with (
                self._session() as session,
                session.request(
                    method,
                    self.base_url + path,
                    headers=self.headers,
                    timeout=(CONNECT_TIMEOUT, timeout),
                    allow_redirects=False,
                    stream=True,
                    **content,
                ) as response,
            ):
                body = b""
                # read1 returns what has arrived, so slow replies meet the deadline.
                while chunk := response.raw.read1(65536):
                    body += chunk
                    if monotonic() > deadline:
                        raise ProviderError("timeout", lost=True)
                    if len(body) > limit:
                        raise ProviderError("incomplete", lost=True)
        except requests.ConnectTimeout:
            raise ProviderError("timeout") from None
        except (requests.Timeout, ReadTimeoutError):
            raise ProviderError("timeout", lost=True) from None
        except (requests.RequestException, HTTPError) as exc:
            reason = getattr(exc.args[0] if exc.args else None, "reason", None)
            unsent = isinstance(reason, NewConnectionError)
            raise ProviderError("unavailable", lost=not unsent) from None
        return response, body

    def _call(self, method, path, timeout, payload=None, **content):
        response, body = self._exchange(method, path, timeout, json=payload, **content)
        try:
            data = json.loads(body)
        except ValueError:
            data = None
        if response.status_code != 200:
            error = data.get("error") if isinstance(data, dict) else None
            if isinstance(error, dict) and error.get("code") == "insufficient_quota":
                raise ProviderError("quota")
            raise _status_error(response.status_code)
        if not isinstance(data, dict):
            raise ProviderError("incomplete", lost=True)
        return data, response.headers.get("x-request-id", "")[:120]


class OpenAICompatibleAdapter(HttpAdapter):
    def list_models(self):
        data, _ = self._call("GET", "/models", 15)
        try:
            return sorted(str(item["id"]) for item in data["data"])
        except (KeyError, TypeError):
            raise ProviderError("incomplete") from None

    def generate(self, request):
        # OpenAI replaced max_tokens. Other servers may only know the old name.
        official = urlsplit(self.base_url).hostname == "api.openai.com"
        limit = "max_completion_tokens" if official else "max_tokens"
        data, request_id = self._call(
            "POST",
            "/chat/completions",
            request.timeout,
            {
                "model": request.model,
                "messages": [
                    {"role": "system", "content": request.system},
                    *request.messages,
                ],
                limit: request.max_output_tokens,
            },
        )
        usage = data.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        try:
            choice = data["choices"][0]
            message = choice["message"]
            text = message.get("content") or ""
            finish = choice.get("finish_reason")
            refused = finish == "content_filter" or bool(message.get("refusal"))
            if not isinstance(text, str):
                raise TypeError
        except (KeyError, IndexError, TypeError, AttributeError):
            raise ProviderError("incomplete", lost=True) from None
        reply = Reply(
            text,
            str(data.get("model") or request.model),
            _count(usage.get("prompt_tokens")),
            _count(usage.get("completion_tokens")),
            request_id,
        )
        outcome = "done" if finish == "stop" else "incomplete"
        return _finish(reply, "refused" if refused else outcome)

    def draw(self, request):
        """OpenAI's image edits. The first picture that it returns is the answer."""
        files = [
            (
                "image[]",
                (
                    f"{number}.{picture_type(image)}",
                    image,
                    f"image/{picture_type(image)}",
                ),
            )
            for number, image in enumerate(request.images, 1)
        ]
        data, request_id = self._call(
            "POST",
            "/images/edits",
            request.timeout,
            limit=MAX_DRAWING,
            data={
                "model": request.model,
                "prompt": request.prompt,
                "size": "1024x1024",
                "quality": "high",
            },
            files=files,
        )
        try:
            picture = _picture(data["data"][0]["b64_json"])
        except (KeyError, IndexError, TypeError):
            raise ProviderError("no_image", lost=True) from None
        usage = data.get("usage")
        usage = usage if isinstance(usage, dict) else {}
        return Drawing(
            picture,
            _count(usage.get("input_tokens")),
            _count(usage.get("output_tokens")),
            request_id,
        )


class AzureSpeechAdapter(HttpAdapter):
    """Voices of one Azure region. Microsoft stores neither the text nor the audio."""

    def __init__(self, key, base_url):
        super().__init__("", base_url)
        self.headers |= {"Ocp-Apim-Subscription-Key": key, "User-Agent": "nasaq"}

    def list_models(self):
        response, body = self._exchange("GET", "/cognitiveservices/voices/list", 15)
        if response.status_code != 200:
            raise _status_error(response.status_code)
        try:
            names = [str(item["ShortName"]) for item in json.loads(body)]
        except (ValueError, KeyError, TypeError):
            raise ProviderError("incomplete") from None
        names = [name for name in names if name.startswith(("ar-", "en-"))]
        return sorted(names, key=lambda name: (not name.startswith("ar-EG"), name))

    def generate(self, request):
        locale = "-".join(request.voice.split("-")[:2])
        ssml = (
            '<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
            f"xml:lang={quoteattr(locale)}><voice name={quoteattr(request.voice)}>"
            f"{request.body}</voice></speak>"
        )
        self.headers |= {
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": "riff-24khz-16bit-mono-pcm",
        }
        response, body = self._exchange(
            "POST", "/cognitiveservices/v1", request.timeout, data=ssml.encode()
        )
        if response.status_code != 200:
            raise _status_error(response.status_code)
        if not body.startswith(b"RIFF") or len(body) <= 44:
            raise ProviderError("incomplete", lost=True)
        request_id = response.headers.get("x-requestid", "")[:120]
        return Audio(body, request.characters, request_id=request_id)


class GeminiSpeechAdapter(HttpAdapter):
    """Google's voices. The sound is 24 kHz mono and arrives while it is being made."""

    # Each has its own daily allowance and both know the same voices. Best first.
    MODELS = ("gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts")
    RATE = 24_000
    LONGEST = 180  # Seconds to make one reply.
    MAX_LINE = 4_000_000

    def __init__(self, key, base_url=GEMINI_URL):
        super().__init__("", base_url)
        self.headers["x-goog-api-key"] = key

    def list_models(self):
        query = {"language_code": "ar-EG", "page_size": 1000}
        data, _ = self._call("GET", "/v1beta/voices", 15, params=query)
        try:
            return sorted(str(item["id"]) for item in data["voices"])
        except (KeyError, TypeError):
            raise ProviderError("incomplete") from None

    def generate(self, request):
        """The same sound as one WAV file."""
        sound = b"".join(self.stream(request))
        data = io.BytesIO()
        with wave.open(data, "wb") as out:
            out.setparams((1, 2, self.RATE, 0, "NONE", ""))
            out.writeframes(sound)
        return Audio(data.getvalue(), request.characters)

    def stream(self, request):
        """Yield 16-bit samples. Only a request that Google refused is sent again."""
        for model in self.MODELS:
            try:
                yield from self._read(model, request)
                return
            except ProviderError as exc:
                if exc.code != "rate_limited" or model == self.MODELS[-1]:
                    raise

    def _payload(self, model, request):
        style = "natural, friendly everyday conversation"
        if request.speed:
            much = "slightly" if abs(request.speed) <= 15 else "much"
            pace = "faster" if request.speed > 0 else "slower"
            style += f", speaking {much} {pace} than usual"
        text = {
            "type": "text",
            "text": request.text,
            "annotations": [{"type": "speech_metadata", "style": style}],
        }
        return {
            "model": model,
            "stream": True,
            "store": False,
            "input": [{"type": "user_input", "content": [text]}],
            "response_format": {"type": "audio"},
            "generation_config": {"speech_config": [{"voice": request.voice}]},
        }

    def _read(self, model, request):
        deadline = monotonic() + self.LONGEST
        odd = b""  # Half a sample, until the rest of it arrives.
        heard = finished = False
        try:
            with (
                self._session() as session,
                session.post(
                    self.base_url + "/v1beta/interactions",
                    headers=self.headers,
                    json=self._payload(model, request),
                    timeout=(CONNECT_TIMEOUT, request.timeout),
                    allow_redirects=False,
                    stream=True,
                ) as response,
            ):
                if response.status_code != 200:
                    raise _status_error(response.status_code)
                while line := response.raw.readline(self.MAX_LINE):
                    if monotonic() > deadline:
                        raise ProviderError("timeout", lost=True)
                    if not line.startswith(b"data:"):
                        continue
                    sound, done = self._event(line[5:].strip())
                    finished = finished or done
                    sound = odd + sound
                    whole = len(sound) & ~1
                    odd = sound[whole:]
                    if whole:
                        heard = True
                        yield sound[:whole]
        except requests.ConnectTimeout:
            raise ProviderError("timeout") from None
        except (requests.Timeout, ReadTimeoutError):
            raise ProviderError("timeout", lost=True) from None
        except (requests.RequestException, HTTPError, OSError) as exc:
            reason = getattr(exc.args[0] if exc.args else None, "reason", None)
            unsent = isinstance(reason, NewConnectionError)
            raise ProviderError("unavailable", lost=not unsent) from None
        if not (heard and finished):
            raise ProviderError("incomplete", lost=True)

    @staticmethod
    def _event(line):
        """The sound in one event, and whether the reply is complete."""
        if line == b"[DONE]":
            return b"", False
        try:
            event = json.loads(line)
            kind = event.get("event_type")
            if kind == "step.delta" and event["delta"].get("type") == "audio":
                return base64.b64decode(event["delta"].get("data") or ""), False
            if kind == "interaction.completed":
                return b"", event["interaction"].get("status") == "completed"
        except (ValueError, KeyError, TypeError, AttributeError):
            raise ProviderError("incomplete", lost=True) from None
        if kind == "error":
            raise ProviderError("unavailable", lost=True)
        return b"", False


class SubscriptionAdapter:
    """Ask the bridge on the owner's computer. Development only."""

    CODES = frozenset(
        "auth quota rate_limited timeout unavailable invalid_request refused "
        "incomplete busy tool_use not_installed no_image".split()
    )

    def __init__(self, kind, url, token):
        self.kind = kind
        self.bridge = OpenAICompatibleAdapter(token, url)

    def _call(self, method, path, timeout, payload=None, **content):
        try:
            data, _ = self.bridge._call(method, path, timeout, payload, **content)
        except ProviderError as exc:
            # The bridge reports provider problems in its body, so this is its own.
            code = "timeout" if exc.code == "timeout" and exc.lost else "bridge"
            if exc.code == "invalid_request":  # Such as one that is too long.
                code = exc.code
            raise ProviderError(code, lost=exc.lost) from None
        if error := data.get("error"):
            raise ProviderError(error if error in self.CODES else "incomplete")
        return data

    def list_models(self):
        names = self._call("GET", f"/models/{self.kind}", 30).get("models")
        if not isinstance(names, list):
            raise ProviderError("incomplete")
        return [str(name) for name in names]

    def generate(self, request):
        *earlier, last = request.messages
        prompt = last["content"]
        if earlier:
            # The programs take one text, so earlier turns become a quoted transcript.
            speakers = {"user": "User", "assistant": "Assistant"}
            lines = [f"{speakers[turn['role']]}: {turn['content']}" for turn in earlier]
            prompt = (
                "Conversation so far:\n"
                + "\n".join(lines)
                + "\n\nReply only to this new message from the user:\n"
                + prompt
            )
        data = self._call(
            "POST",
            "/generate",
            request.timeout + 30,  # The bridge may wait for another answer first.
            {
                "kind": self.kind,
                "model": request.model,
                "system": request.system,
                "prompt": prompt,
                "timeout": request.timeout,
            },
        )
        if not isinstance(data.get("text"), str):
            raise ProviderError("incomplete")
        reply = Reply(
            data["text"],
            str(data.get("model") or request.model),
            _count(data.get("input_tokens")),
            _count(data.get("output_tokens")),
        )
        return _finish(reply, "done")

    def draw(self, request):
        data = self._call(
            "POST",
            "/draw",
            request.timeout + 30,
            {
                "kind": self.kind,
                "model": request.model,
                "prompt": request.prompt,
                "images": [base64.b64encode(i).decode() for i in request.images],
                "timeout": request.timeout,
            },
            limit=MAX_DRAWING,
        )
        return Drawing(
            _picture(data.get("image")),
            _count(data.get("input_tokens")),
            _count(data.get("output_tokens")),
        )
