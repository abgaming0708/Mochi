"""Download the speech model for "Talk to Mochi" (486 MB, once) into speech-model/.

    .venv\\Scripts\\python.exe scripts\\get_speech_model.py

Needed before building Mochi or running it from source. The app itself never downloads it.
Model: Systran/faster-whisper-small.en (MIT licence), at one fixed version, checked by SHA-256.
"""

import hashlib
import urllib.request
from pathlib import Path

URL = "https://huggingface.co/Systran/faster-whisper-small.en/resolve/d1d751a5f8271d482d14ca55d9e2deeebbae577f/"
SHA256 = {
    "config.json": "666a9605530ac1f61fa8177f3702b4dacec9966749e42610839fcc32661d5fae",
    "tokenizer.json": "929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df",
    "vocabulary.txt": "ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf",
    "model.bin": "62b2a45b05ee59acb4a5341b33ee35e041395d378d418a18acfe4c9e768ee37a",
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def main() -> None:
    folder = Path(__file__).resolve().parent.parent / "speech-model"
    folder.mkdir(exist_ok=True)
    for name, want in SHA256.items():
        path = folder / name
        if path.is_file() and sha256(path) == want:
            print(f"{name}: already there")
            continue
        print(f"{name}: downloading...")
        part = path.with_suffix(".part")
        with urllib.request.urlopen(URL + name, timeout=60) as r, open(part, "wb") as f:  # nosec B310 - fixed https address
            while block := r.read(1 << 20):
                f.write(block)
        if sha256(part) != want:
            part.unlink()
            raise SystemExit(f"{name}: the download is damaged, please try again")
        part.replace(path)
    print("Speech model ready.")


if __name__ == "__main__":
    main()
