"""Per-user interface preferences (appearance, navigation, home layout, workspace label, job-list defaults).

The browser validates every key against a strict allow-list (static/prefs.js); the server stores a bounded copy per user
so the same personalisation follows the user across devices. Nothing here may hold secrets or account data.
"""
from __future__ import annotations

import json
from typing import Any

KEY = "ui.prefs"
MAX_BYTES = 16384
MAX_LIST = 60
MAX_STR = 200
MAX_VIEWS = 12

# Must match the keys of Prefs.DEFAULTS in static/prefs.js.
ALLOWED = frozenset({
    "theme", "mode", "density", "fontScale", "motion", "contrast", "accent", "sidebar", "landing", "blur", "locale", "dateFmt",
    "currency", "toast", "shortcuts", "displayName", "workspaceName", "maskIdentity", "navHidden", "navOrder", "navPinned",
    "homeOrder", "homeHidden", "jobsPageSize", "jobsView", "jobsSort", "jobsChips", "jobViews",
})


def _scalar(v: Any) -> bool:
    return v is None or isinstance(v, (bool, int, float)) or (isinstance(v, str) and len(v) <= MAX_STR)


def _check(key: str, value: Any) -> None:
    if key == "jobViews":
        if not isinstance(value, dict) or len(value) > MAX_VIEWS:
            raise ValueError(f"jobViews must be an object with at most {MAX_VIEWS} views")
        for vid, view in value.items():
            if not isinstance(vid, str) or len(vid) > 40 or not isinstance(view, dict):
                raise ValueError("invalid saved view")
            if not isinstance(view.get("name"), str) or len(view["name"]) > 40 or not isinstance(view.get("f", {}), dict):
                raise ValueError("invalid saved view")
            if not all(isinstance(k, str) and _scalar(v) for k, v in view.get("f", {}).items()):
                raise ValueError("invalid saved view filter")
        return
    if isinstance(value, list):
        if len(value) > MAX_LIST or not all(isinstance(x, str) and len(x) <= 40 for x in value):
            raise ValueError(f"{key} must be a list of short strings")
        return
    if not _scalar(value):
        raise ValueError(f"{key} has an unsupported value")


def clean(body: Any) -> dict:
    """Return a validated copy or raise ValueError. Unknown keys are rejected so typos are not silently stored."""
    if not isinstance(body, dict):
        raise ValueError("preferences must be a JSON object")
    unknown = set(body) - ALLOWED
    if unknown:
        raise ValueError(f"unknown keys: {sorted(unknown)}")
    for k, v in body.items():
        _check(k, v)
    if len(json.dumps(body)) > MAX_BYTES:
        raise ValueError("preferences are too large")
    return dict(body)
