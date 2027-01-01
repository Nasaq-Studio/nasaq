"""The Arabic voice on this device. It writes neither text nor audio to disk."""

import io
import re
import wave
from functools import lru_cache
from threading import Lock

MAX_PHRASE = 220
_lock = Lock()


class SpeechError(Exception):
    pass


@lru_cache(maxsize=1)
def _voice():
    import onnxruntime

    onnxruntime.disable_telemetry_events()
    from piper_tts import PiperVoice

    return PiperVoice.load("/models/arabic.onnx")


def synthesize(text):
    if not 1 <= len(text) <= MAX_PHRASE:
        raise SpeechError("invalid")
    # Pass plain words to Piper. Strip phoneme delimiters and markup.
    text = re.sub(r"[\u0640\u064b-\u065f\u0670]", "", text)
    phrase = re.sub(r"[^\w\s؟،؛,.!?:٪%-]", " ", text)
    phrase = " ".join(phrase.split())
    if not any(char.isalnum() for char in phrase):
        raise SpeechError("invalid")
    # The first phrase also loads the voice, which takes several seconds.
    if not _lock.acquire(timeout=12):
        raise SpeechError("busy")
    try:
        data = io.BytesIO()
        with wave.open(data, "wb") as wav:
            _voice().synthesize_wav(phrase, wav)
        if data.tell() <= 44:
            raise SpeechError("voice")
        return data.getvalue()
    except SpeechError:
        raise
    except Exception:
        # Do not expose native runtime errors or private reply text in logs.
        raise SpeechError("voice") from None
    finally:
        _lock.release()
