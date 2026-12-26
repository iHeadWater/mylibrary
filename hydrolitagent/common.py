import unicodedata


class Problem(Exception):
    """Stable, caller-safe error code."""


def clean(text, limit):
    return (
        isinstance(text, str)
        and 0 < len(text) <= limit
        and text == text.strip()
        and not any(unicodedata.category(char).startswith("C") for char in text)
    )
