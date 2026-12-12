import re

_NAME_RE = re.compile(r"^[A-Za-zА-Яа-яЁёІіЇїЄєҐґ'’ʼ`\-]+$")


def normalize_phone(raw: str) -> str | None:
    """Return the phone in +380XXXXXXXXX form (or +<digits> for foreign numbers), or None if invalid."""
    digits = re.sub(r"\D", "", raw or "")
    if re.fullmatch(r"0\d{9}", digits):
        return "+38" + digits
    if re.fullmatch(r"380\d{9}", digits):
        return "+" + digits
    if raw.strip().startswith("+") and 10 <= len(digits) <= 15:
        return "+" + digits
    return None


def validate_full_name(raw: str) -> str | None:
    """Require first and last name: 2-4 words of letters, up to 100 chars."""
    words = (raw or "").split()
    if not 2 <= len(words) <= 4 or len(" ".join(words)) > 100:
        return None
    if not all(_NAME_RE.match(w) and len(w) >= 2 for w in words):
        return None
    return " ".join(w[:1].upper() + w[1:] for w in words)


def validate_text(raw: str | None, min_len: int, max_len: int) -> str | None:
    text = re.sub(r"\s+", " ", raw or "").strip()
    return text if min_len <= len(text) <= max_len else None
