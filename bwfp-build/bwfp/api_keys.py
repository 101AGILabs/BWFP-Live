"""API keys for the BWFP live service (/api/task).

The live API is open by default: when no keys are configured, /api/task
works exactly as it always has — anyone can call it, which is how the
testing and the Challenge run.

Keys switch on the moment BWFP_API_KEYS is set (Vercel env var,
Production, comma-separated for more than one key). From then on, a
call to /api/task must carry a valid key, or it halts at the door with
the reasoned why — no pipeline run, no growth, no brain call, no
Groq tokens spent. /api/identity stays public always: it is the
shareable health check, it answers nothing, and it needs no key.

A key is sent as the X-BWFP-Key header, or as the "api_key" field in
the JSON body, or as the ?api_key=... query. Keys are compared in
constant time and are never logged or returned.

Keys live in the environment only, exactly like GROQ_API_KEY. Never
put a real key in code, in chat, in a file, or in memory. A buyer
gets their key after they pay; Tony adds it to the Vercel env var
and redeploys. Revoking a key is deleting it from that list.

This module reads the environment at call time, not import time, so
tests can switch keys on and off.

What this is NOT: there is no metering, no quota, and no per-key
usage count in this version — Vercel serverless is stateless, so a
count kept in memory would reset on every cold start. The key gate
stops unpaid use; exact metering is a later build, or RapidAPI's
proxy, which meters for you.
"""

import hmac
import os

ENV_VAR = "BWFP_API_KEYS"

MISSING_KEY_WHY = (
    "no API key was given — this system now requires a key, so the "
    "request stops here, before any layer runs. Send the key as the "
    "X-BWFP-Key header, or as the api_key field, or as ?api_key=..."
)
WRONG_KEY_WHY = (
    "the API key given does not match any key for this system, so the "
    "request stops here, before any layer runs. Check the key and try "
    "again, or ask for a new one."
)


def _configured_keys() -> list:
    """The keys from the environment, as a list. Empty when none are set."""
    raw = os.environ.get(ENV_VAR) or ""
    return [part.strip() for part in raw.split(",") if part.strip()]


def keys_configured() -> bool:
    """True when at least one key is set — that is when the gate is on."""
    return bool(_configured_keys())


def is_valid_key(candidate) -> bool:
    """True when the candidate matches a configured key (constant time)."""
    if not isinstance(candidate, str) or not candidate:
        return False
    return any(hmac.compare_digest(candidate, key) for key in _configured_keys())


def check_api_key(provided) -> tuple:
    """Gate check for /api/task. Returns (allowed, why).

    allowed is True when no keys are configured (open, as today) or
    when the provided key matches. Otherwise allowed is False and why
    carries the reasoned why for the halt.
    """
    if not keys_configured():
        return True, ""
    if not provided or not isinstance(provided, str) or not provided.strip():
        return False, MISSING_KEY_WHY
    if is_valid_key(provided.strip()):
        return True, ""
    return False, WRONG_KEY_WHY
