"""Offline check on recorders without the person / vehicle search:

    python tests/test_detections.py

Such a recorder answers the search with an HTTP error. That has to be read as
"not offered here", then left alone for a while, not logged on every page load.

detections.py needs Home Assistant to import, so only the functions under test
are taken out of it.
"""

from __future__ import annotations

import ast
import asyncio
import json
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "hikvision_nvr"
WANTED = {"_search", "_mark", "_unsupported", "_stamp", "DetectionsUnsupported"}


class HikvisionError(Exception):
    pass


class AuthError(HikvisionError):
    pass


class ConnectionFailed(HikvisionError):
    pass


class UnsupportedOperation(HikvisionError):
    pass


def _load(clock) -> dict:
    source = COMPONENT / "detections.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    body = [n for n in tree.body if getattr(n, "name", None) in WANTED]
    assert {n.name for n in body} == WANTED
    scope = {
        "json": json,
        "re": re,
        "uuid": uuid,
        "time": SimpleNamespace(time=lambda: clock[0]),
        "dt_util": SimpleNamespace(as_utc=lambda value: value),
        "HikvisionError": HikvisionError,
        "AuthError": AuthError,
        "UnsupportedOperation": UnsupportedOperation,
        "_LOGGER": SimpleNamespace(info=lambda *args: None),
        "MAX_PAGES": 1,
        "PAGE": 50,
        "SEARCH_PATH": "/ISAPI/ContentMgmt/eventRecordSearch?format=json",
        "UNSUPPORTED_KEY": "unsupported",
        "UNSUPPORTED_RETRY": 6 * 3600,
    }
    exec(compile(ast.Module(body=body, type_ignores=[]), str(source), "exec"), scope)
    return scope


def check_search(scope: dict, label: str, error: Exception, want: type) -> None:
    async def request(*args, **kwargs):
        raise error

    coordinator = SimpleNamespace(api=SimpleNamespace(request=request, local_tz=UTC))
    now = datetime.now(UTC)
    try:
        asyncio.run(scope["_search"](coordinator, 1, now, now))
    except Exception as err:
        assert type(err) is want, f"{label}: got {err!r}"
    else:
        raise AssertionError(f"{label}: nothing raised")
    print(f"{label:<34}: ok")


def main() -> None:
    clock = [1_000_000.0]
    scope = _load(clock)
    unsupported = scope["DetectionsUnsupported"]

    def refused(status: int) -> HikvisionError:
        # The message isapi.py raises.
        path = scope["SEARCH_PATH"]
        return HikvisionError(f"POST {path} returned HTTP {status}")

    for status in (400, 404, 405, 501):
        check_search(scope, f"HTTP {status} means not offered", refused(status), unsupported)
    check_search(scope, "HTTP 503 stays an error", refused(503), HikvisionError)
    check_search(
        scope, "lost connection stays an error", ConnectionFailed("gone"), ConnectionFailed
    )

    hass = SimpleNamespace(data={})
    recorder = SimpleNamespace(device_id="nvr")
    for attempt in ("first", "second"):
        assert not scope["_unsupported"](hass, recorder), attempt
        scope["_mark"](hass, recorder, False)
        assert scope["_unsupported"](hass, recorder), f"{attempt} wait did not start"
        clock[0] += 6 * 3600 + 1
    print("left alone after every refusal    : ok")

    for source in COMPONENT.glob("*.py"):
        stray = re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", source.read_text(encoding="utf-8"))
        assert not stray, f"invisible control character in {source.name}"
    print("no invisible characters in source : ok")
    print("ALL DETECTION CHECKS PASSED")


if __name__ == "__main__":
    main()
