"""Interface language: Simplified Chinese (the source text) or English.

Chinese stays the canonical form everywhere below the interface. Subject names, delivery
states and evidence texts are stored in the library and compared as values, so they are
translated only where they are shown. That also lets an existing library switch language
without a new scan.

``tr`` translates fixed interface text; ``say`` translates finished text that comes out of
the analysis or the library, including text saved by earlier versions.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache

from .english import CATALOG

LANGUAGES = {"zh": "简体中文", "en": "English"}  # always shown in their own language
SYSTEM = "system"

_current = "zh"
_PLURAL = re.compile(r"\{(\d+)\|([^|}]*)\|([^}]*)\}")
_FIELD = re.compile(r"\{\d*(?::[^}]*)?\}")
_CJK = re.compile(r"[\u3001-\u301f\u3400-\u9fff\uff01-\uff60]")  # characters and full-width punctuation
_FILE = re.compile(r"[^。\n]*\.(?=\w*[^\W\d])\w{2,5}")  # a file name is never translated; "0.60" is a number


def current() -> str:
    return _current


def use(language: str) -> None:
    global _current
    if language not in LANGUAGES:
        raise ValueError(f"Unknown interface language: {language}")
    _current = language


def system_language() -> str:
    """Chinese if the user's preferred interface language is any Chinese, otherwise English."""
    from PySide6.QtCore import QLocale

    preferred = QLocale().uiLanguages()
    return "zh" if preferred and preferred[0].lower().startswith("zh") else "en"


def resolve(*choices: str | None) -> str:
    """First explicit choice, then FRAMESIFT_LANGUAGE, then the system language."""
    for choice in (*choices, os.environ.get("FRAMESIFT_LANGUAGE")):
        if choice == SYSTEM:
            break
        if choice in LANGUAGES:
            return choice
    return system_language()


def _fill(template: str, args: tuple) -> str:
    template = _PLURAL.sub(lambda m: m[2] if args[int(m[1])] in (1, "1") else m[3], template)
    return template.format(*args)


def tr(text: str, *args) -> str:
    """Interface text; ``{0}``, ``{1}`` … are filled from ``args``. Catalog entries may use
    ``{0|photo|photos}`` to follow a number."""
    if _current == "en":
        text = CATALOG.get(text, text)
    return _fill(text, args) if args else text


@lru_cache(maxsize=1)
def _patterns() -> list[tuple[re.Pattern, str, list[bool]]]:
    """Catalog entries with fields, as patterns that recognise the finished sentence. Those
    with the most fixed text come first, so the most specific sentence wins."""
    found = []
    for source, target in CATALOG.items():
        if _FIELD.search(source):
            fixed = _FIELD.split(source)
            # Inside brackets a field may hold a whole list, commas included.
            lists = [part.endswith("（") for part in fixed[:-1]]
            found.append((sum(map(len, fixed)), "(.+?)".join(map(re.escape, fixed)), target, lists))
    found.sort(key=lambda item: -item[0])
    return [(re.compile(pattern, re.DOTALL), target, lists) for _, pattern, target, lists in found]


def say(text: str) -> str:
    """Finished Chinese text in the interface language; unknown text is returned unchanged."""
    if _current != "en" or not text or not _CJK.search(text) or _FILE.fullmatch(text):
        return text
    return _say(text)


def _inner(text: str) -> str:
    """A translated part inside a sentence: "Aircraft" becomes "aircraft", "RAW" stays."""
    result = say(text)
    if result != text and result[:1].isupper() and result[1:2].islower():
        return result[0].lower() + result[1:]
    return result


def _whole(part: str, a_list: bool) -> bool:
    """Whether a pattern's field holds one part, not the rest of this clause and the next."""
    return "\n" not in part and "。" not in part and (a_list or "，" not in part or part[0] in "，（")


# Text is assembled from sentences and lists. Split at the outermost joint first.
_JOINTS = (("；", "; "), ("、", ", "), ("，", ", "), ("：", ": "))


@lru_cache(maxsize=8192)
def _say(text: str) -> str:
    exact = CATALOG.get(text)
    if exact is not None:
        return exact
    for joint in ("\n", " · "):
        if joint in text:
            return joint.join(map(say, text.split(joint)))
    error = re.fullmatch(r"(\w+(?:Error|Exception)): (.+)", text, re.DOTALL)
    if error:
        return f"{error[1]}: {say(error[2])}"
    sentences = re.findall(r"[^。]*。|[^。]+$", text)
    if len(sentences) > 1:
        return " ".join(say(sentence).strip() for sentence in sentences)
    for pattern, target, lists in _patterns():
        match = pattern.fullmatch(text)
        if match and all(map(_whole, match.groups(), lists)):
            parts = [say(part) if target.startswith(f"{{{n}}}") else _inner(part)
                     for n, part in enumerate(match.groups())]
            return _fill(target, tuple(parts))
    if text.endswith("。"):  # a sentence whose text is catalogued without its full stop
        return say(text[:-1]).rstrip(".") + "."
    for joint, english in _JOINTS:
        if joint in text:
            first, *rest = text.split(joint)
            return english.join([say(first), *map(_inner, rest)])
    return text
