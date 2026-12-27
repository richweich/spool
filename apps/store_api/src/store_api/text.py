"""Free text from customers that the store keeps and shows again: gift messages and engravings.
It ends up on packing slips, in emails and in the admin pages, so it is cleaned once,
on the way in, and stored clean.

- **NFC normalization:** "é" typed as one code point or as "e" plus an accent is the same text,
  and the same length.
- **Line breaks** become `\\n` and tabs spaces; trailing spaces on a line and blank lines at
  the ends go.
- **Refused:** control characters (anything that isn't printable, except the line break), and
  the bidirectional overrides that make text display in a different order than it is stored
  (the trick behind "Trojan Source"). Emoji stay, including joined ones like 👩‍❤️‍👨: their
  zero-width joiner and variation selectors are allowed.

HTML is not stripped: the text is stored as typed and escaped wherever it is shown.
"""

import unicodedata

# Bidirectional embeddings, overrides and isolates (U+202A-U+202E, U+2066-U+2069), plus the
# invisible marks that only exist to reorder text.
_BIDI_CONTROLS = frozenset("‪‫‬‭‮⁦⁧⁨⁩‎‏")
# Format characters emoji need: zero-width joiner, and tag characters for flag sequences.
_ALLOWED_FORMAT = frozenset("‍")


class UnsafeText(ValueError):
    """The text has characters we don't keep. The message is written for customers."""


def clean_text(value: str, *, max_length: int, max_lines: int) -> str | None:
    """The text as the store keeps it, or None if nothing is left. Raises UnsafeText."""
    text = value.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ")  # pasted text
    text = unicodedata.normalize("NFC", text)
    for char in text:
        if char == "\n":
            continue
        category = unicodedata.category(char)
        is_tag = "\U000e0020" <= char <= "\U000e007f"  # subdivision flags (England, Scotland)
        if char in _BIDI_CONTROLS or (
            category in ("Cc", "Cf", "Cs", "Co", "Cn")
            and char not in _ALLOWED_FORMAT
            and not is_tag
        ):
            raise UnsafeText("Remove the hidden or special characters and try again.")
    lines = [line.rstrip() for line in text.split("\n")]
    text = "\n".join(lines).strip("\n").strip()
    if not text:
        return None
    if len(text) > max_length:
        raise UnsafeText(f"Keep it to {max_length} characters.")
    if text.count("\n") + 1 > max_lines:
        raise UnsafeText(f"Keep it to {max_lines} lines.")
    return text


ENGRAVING_MAX = 30
_VARIATION_SELECTORS = str.maketrans("", "", "\ufe0e\ufe0f")  # what phones add after a symbol
_ENGRAVABLE_SYMBOLS = frozenset("+=°♥")


def clean_engraving(value: str) -> str | None:
    """One line an engraver can cut: letters of any language, digits, punctuation and a few
    symbols, but no emoji. Runs of spaces become one, so the same words are the same engraving.
    None if nothing is left. Raises UnsafeText."""
    text = " ".join(value.translate(_VARIATION_SELECTORS).split())
    cleaned = clean_text(text, max_length=ENGRAVING_MAX, max_lines=1)
    for char in cleaned or "":
        # Letters, marks (accents, vowel signs), numbers, punctuation.
        if unicodedata.category(char)[0] not in "LMNP" and char not in _ENGRAVABLE_SYMBOLS | {" "}:
            raise UnsafeText(
                "We can engrave letters, numbers and punctuation, not emoji or symbols."
            )
    return cleaned
