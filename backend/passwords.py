"""
passwords.py - strong passwords & passphrases, generated with Python's `secrets`
module (cryptographically secure randomness, unlike `random`).

  * Copying marks the text as private, so neither Mochi's clipboard history nor
    Windows' clipboard history keeps it, and it's wiped from the clipboard
    after 30 seconds (unless you've copied something else since).
  * Generated passwords are never saved or logged.
"""

from __future__ import annotations

import math
import secrets
import string
import threading

from . import paths, winclip
from .logger import get_logger
from .modules import FeatureModule

log = get_logger("passwords")

AMBIGUOUS = set("Il1O0o|`'\"")
SYMBOLS = "!@#$%^&*()-_=+[]{};:,.?/"
CLEAR_AFTER = 30


def charset(upper=True, lower=True, digits=True, symbols=True, avoid_ambiguous=False) -> list[str]:
    pools = []
    if lower:
        pools.append(string.ascii_lowercase)
    if upper:
        pools.append(string.ascii_uppercase)
    if digits:
        pools.append(string.digits)
    if symbols:
        pools.append(SYMBOLS)
    if avoid_ambiguous:
        pools = ["".join(c for c in p if c not in AMBIGUOUS) for p in pools]
    return [p for p in pools if p]


def generate_password(length=16, upper=True, lower=True, digits=True, symbols=True, avoid_ambiguous=False) -> str:
    length = int(length)
    if not 6 <= length <= 128:
        raise ValueError("Length must be 6-128")
    pools = charset(upper, lower, digits, symbols, avoid_ambiguous)
    if not pools:
        raise ValueError("Pick at least one kind of character")
    alphabet = "".join(pools)
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length))
        # make sure every chosen kind appears at least once (when it fits)
        if length < len(pools) or all(any(c in p for c in pw) for p in pools):
            return pw


_words: list[str] | None = None


def wordlist() -> list[str]:
    global _words
    if _words is None:
        _words = paths.resource("assets", "eff_large_wordlist.txt").read_text(encoding="utf-8").split()
    return _words


def generate_passphrase(words=5, separator="-", capitalize=True, add_number=True) -> str:
    words = int(words)
    if not 3 <= words <= 12:
        raise ValueError("Use 3-12 words")
    sep = str(separator)[:3]
    picked = [secrets.choice(wordlist()) for _ in range(words)]
    if capitalize:
        picked = [w.capitalize() for w in picked]
    if add_number:
        picked.append(str(secrets.randbelow(90) + 10))
    return sep.join(picked)


def entropy_bits(length=16, upper=True, lower=True, digits=True, symbols=True, avoid_ambiguous=False) -> float:
    size = len("".join(charset(upper, lower, digits, symbols, avoid_ambiguous)))
    return round(int(length) * math.log2(size), 1) if size else 0.0


def passphrase_bits(words=5, add_number=True) -> float:
    return round(int(words) * math.log2(7776) + (math.log2(90) if add_number else 0), 1)


def strength(bits: float) -> str:
    if bits < 40:
        return "weak"
    if bits < 60:
        return "okay"
    if bits < 80:
        return "strong"
    return "very strong"


class PasswordsModule(FeatureModule):
    name = "passwords"
    title = "Password generator"
    description = "Strong passwords and passphrases (copied privately, cleared after 30 s)"

    @property
    def actions(self):
        return {"generate": self.generate, "copy": self.copy}

    def generate(self, mode="password", **opts) -> dict:
        if mode == "passphrase":
            keys = ("words", "separator", "capitalize", "add_number")
            o = {k: opts[k] for k in keys if k in opts}
            value = generate_passphrase(**o)
            bits = passphrase_bits(o.get("words", 5), o.get("add_number", True))
        else:
            keys = ("length", "upper", "lower", "digits", "symbols", "avoid_ambiguous")
            o = {k: opts[k] for k in keys if k in opts}
            value = generate_password(**o)
            bits = entropy_bits(**o)
        return {"value": value, "bits": bits, "strength": strength(bits)}

    def copy(self, value: str) -> None:
        value = str(value)[:256]
        seq = winclip.set_text(value, private=True)
        timer = threading.Timer(CLEAR_AFTER, lambda: self._clear(seq))
        timer.daemon = True
        timer.start()

    @staticmethod
    def _clear(seq: int) -> None:
        try:
            if winclip.clear_if(seq):
                log.info("Cleared a copied password from the clipboard")
        except Exception:
            log.debug("clipboard clear failed", exc_info=True)
