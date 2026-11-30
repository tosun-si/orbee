"""Turns Google API errors into short reasons a person can act on."""

from __future__ import annotations

import re

from google.api_core.exceptions import GoogleAPICallError

_REST_PREFIX = re.compile(r"^(GET|POST|PUT|PATCH|DELETE) \S+: ")


def reason(exc: GoogleAPICallError) -> str:
    """The API's message without the `POST https://...: ` prefix of REST clients."""
    return _REST_PREFIX.sub("", exc.message or str(exc))
