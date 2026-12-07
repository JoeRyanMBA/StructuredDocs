"""Small sanitizers for untrusted text crossing response boundaries."""

import bleach


def clean_plain_text(value):
    """Remove all markup from a value intended to be rendered as plain text."""
    if value is None:
        return None
    return bleach.clean(str(value), tags=[], attributes={}, strip=True)
