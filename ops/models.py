"""Acquire pinned speech models, and Qwen with --local-model. Never load a partial or unverified download."""

import hashlib
import shutil
import sys
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1] / ".local"
ARABIC = (
    "rhasspy/piper-voices/resolve/b35e8d70c72a6e090b48d2886a80bce91d8a9593/"
    "ar/ar_JO/kareem/medium/ar_JO-kareem-medium.onnx"
)
MODELS = [
    (
        "arabic.onnx",
        ARABIC,
        "4b8adef5312e5fce20abb2b10a2426f423b83a662e1dbb32aa12127a4af38bca",
    ),
    (
        "arabic.onnx.json",
        ARABIC + ".json",
        "09f4f2134f392f7bd006708252bead7e0b836c51d368df0133dbd0f8efce3f22",
    ),
    (
        "qwen.gguf",
        "unsloth/Qwen3-1.7B-GGUF/resolve/d7f544eead698dbd1f15126ef60b45a1e1933222/Qwen3-1.7B-Q4_K_M.gguf",
        "b139949c5bd74937ad8ed8c8cf3d9ffb1e99c866c823204dc42c0d91fa181897",
    ),
    (
        "voice.bin",
        "ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-base.bin",
        "60ed5bc3dd14eea856493d334349b405782ddcaf0028d4b5df4088345fba2efe",
    ),
]


def verify(path, expected):
    with path.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != expected:
            raise SystemExit(f"Checksum mismatch: {path}")


if __name__ == "__main__":
    ROOT.mkdir(mode=0o700, exist_ok=True)
    for filename, remote, digest in MODELS:
        if filename == "qwen.gguf" and "--local-model" not in sys.argv[1:]:
            continue
        target = ROOT / filename
        if not target.exists():
            print(f"Downloading {filename} from Hugging Face...", flush=True)
            partial = ROOT / (filename + ".download")
            with urlopen(f"https://huggingface.co/{remote}", timeout=240) as response:
                with partial.open("wb") as out:
                    shutil.copyfileobj(response, out)
            verify(partial, digest)
            partial.replace(target)
        else:
            verify(target, digest)
