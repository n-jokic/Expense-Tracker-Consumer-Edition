"""Canonical identity handling for dashboard sync records."""

from uuid import UUID


def canonical_dashboard_id(value) -> str:
    """Return a UUID in its canonical string form, without version limits."""
    try:
        text = str(value)
        if text[:9].casefold() == "urn:uuid:":
            text = "urn:uuid:" + text[9:]
        return str(UUID(text))
    except (AttributeError, TypeError, ValueError, UnicodeError) as exc:
        raise ValueError("dashboard id must be a valid UUID") from exc


def dashboard_id_matches(stored_id, canonical_id: str) -> bool:
    """Match valid legacy UUID representations without accepting malformed ids."""
    try:
        return canonical_dashboard_id(stored_id) == canonical_id
    except ValueError:
        return False
