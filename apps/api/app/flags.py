import logging
from collections.abc import Mapping

from fastapi import HTTPException, Request, WebSocket

logger = logging.getLogger(__name__)
FLAG_KEYS = ("voice", "minors", "public_ai")


def minors_enabled(request: Request | WebSocket) -> bool:
    return bool(getattr(request.app.state, "feature_flags", {}).get("minors", False))


def require_minor_access(request: Request | WebSocket, is_minor: bool, consent_status: str) -> None:
    if is_minor and (not minors_enabled(request) or consent_status == "revoked"):
        raise HTTPException(403, "MINORS_DISABLED")


def effective_flags(
    environment: str,
    records: Mapping[str, tuple[bool, str | None]],
) -> dict[str, bool]:
    flags: dict[str, bool] = {}
    for key in FLAG_KEYS:
        enabled, reference = records.get(key, (False, None))
        reference = (reference or "").strip()
        valid_reference = bool(reference) and (
            environment == "local" or not reference.startswith("LOCAL-DEV-TEST-")
        )
        flags[key] = enabled and valid_reference
        if enabled and not valid_reference:
            logger.warning("Feature flag disabled due to invalid sign-off: %s", key)
    return flags
