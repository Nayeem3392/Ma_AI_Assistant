"""Answer-length policy: short by default, detail only on request.

Default spoken replies are at most two short paragraphs (about 30-60
words, 2-3 sentences). A lengthy answer is given only when the user asks for more:
"more", "more details", "explain in detail", "tell me more", ...
"""
from __future__ import annotations

import re

MAX_PARAGRAPHS = 2
MAX_WORDS = 60
MAX_SENTENCES = 3
DETAIL_MAX_WORDS = 650

_MORE_PHRASES = {
    "more", "more details", "more detail", "tell me more",
    "explain in detail", "explain more", "explain further",
    "give more details", "give me more details", "details",
    "detailed", "in detail", "elaborate", "expand on that",
    "tell me in detail", "full details", "complete details",
    "more information", "more info", "continue", "go on",
    "explain that in detail", "explain it in detail",
    "explain in details", "more details please",
}

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def is_more_request(text: str) -> bool:
    """True for 'more', 'tell me more', 'explain in detail', ..."""
    cleaned = re.sub(r"[^a-z ]+", " ", (text or "").lower())
    cleaned = " ".join(cleaned.split())
    cleaned = re.sub(r"^(?:please|ma|jarvis|hey ma|hey jarvis)\s+", "", cleaned)
    cleaned = re.sub(r"\s+please$", "", cleaned)
    return cleaned in _MORE_PHRASES


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_END.split(text.strip()) if s.strip()]


def shorten_answer(text: str, max_paragraphs: int = MAX_PARAGRAPHS,
                   max_words: int = MAX_WORDS) -> str:
    """Trim to at most ``max_paragraphs`` short paragraphs / ``max_words``.

    Keeps whole sentences where possible so the spoken answer still
    sounds natural; never cuts mid-sentence unless one sentence alone
    is longer than the whole budget.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return cleaned
    # Strip markdown-ish decoration that sounds bad read aloud.
    cleaned = re.sub(r"^\s{0,3}#{1,6}\s+", "", cleaned, flags=re.MULTILINE)
    cleaned = cleaned.replace("**", "").replace("__", "")
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", cleaned) if p.strip()]
    kept: list[str] = []
    words_left = max_words
    sentences_left = MAX_SENTENCES
    for paragraph in paragraphs[:max_paragraphs]:
        flat = " ".join(paragraph.split())
        chosen: list[str] = []
        for sentence in _sentences(flat):
            if sentences_left <= 0:
                break
            count = len(sentence.split())
            if count <= words_left:
                chosen.append(sentence)
                words_left -= count
                sentences_left -= 1
            elif not chosen and not kept:
                # One very long sentence: keep its first max_words words.
                chosen.append(" ".join(sentence.split()[:words_left]).rstrip(",;:") + ".")
                words_left = 0
                break
            else:
                break
        if chosen:
            kept.append(" ".join(chosen))
        if words_left <= 0:
            break
    result = "\n\n".join(kept).strip()
    return result or " ".join(cleaned.split()[:max_words])


def cap_detailed(text: str, max_words: int = DETAIL_MAX_WORDS) -> str:
    """Cap a detailed answer so speech does not run forever."""
    cleaned = (text or "").strip()
    if len(cleaned.split()) <= max_words:
        return cleaned
    kept: list[str] = []
    total = 0
    for sentence in _sentences(" ".join(cleaned.split())):
        count = len(sentence.split())
        if total + count > max_words:
            break
        kept.append(sentence)
        total += count
    return " ".join(kept) or " ".join(cleaned.split()[:max_words])


def looks_like_text_panel(text: str) -> bool:
    """Long / list / code answers belong in the expandable text panel."""
    if not text:
        return False
    if "```" in text:
        return True
    lines = [ln for ln in text.splitlines() if ln.strip()]
    list_lines = sum(1 for ln in lines
                     if re.match(r"\s*(?:[-*•]|\d+[.)])\s+", ln))
    # Normal short answers (<=60 words) must NEVER auto-expand the HUD.
    return len(text) > 900 or len(lines) > 10 or list_lines >= 3
