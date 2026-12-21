"""Tests for the BWFP API key gate (bwfp/api_keys.py + service handle_task).

Runnable:  python3 tests/test_api_keys.py

Covers, with NO real key and NO network:
  1. No keys configured: /api/task is open, exactly as before — a plain
     task completes, and a random key sent along is ignored.
  2. Keys configured: a missing key halts at the door — 401, halted_at
     "key", growth 0, no pipeline run.
  3. Keys configured: a wrong key halts the same way.
  4. Keys configured: the right key completes the task.
  5. The key arrives by header argument, by "api_key" body field, or
     by the handle_task api_key argument — all three work.
  6. A blank or whitespace key counts as missing.
  7. /api/identity stays public: it carries no key logic.

All keys here are clearly fake test values. No real key appears in
this file, in code, in chat, or in memory. Real keys live only in
the BWFP_API_KEYS Vercel env var.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.pop("GROQ_API_KEY", None)
os.environ.pop("BWFP_API_KEYS", None)

from bwfp.api_keys import check_api_key, is_valid_key, keys_configured
from bwfp.service import handle_task, identity_payload, reset_system

ALICE = "test-key-alice-001"
BOB = "test-key-bob-002"
WRONG = "test-key-not-real"


def _set_keys(value):
    if value is None:
        os.environ.pop("BWFP_API_KEYS", None)
    else:
        os.environ["BWFP_API_KEYS"] = value


def _plain_task():
    return {"task": "Summarize what the three identities in Layer 1 are."}


def test_no_keys_configured_gate_is_open():
    _set_keys(None)
    assert keys_configured() is False
    allowed, why = check_api_key(None)
    assert allowed is True and why == ""
    allowed, why = check_api_key("anything-at-all")
    assert allowed is True, why


def test_no_keys_configured_task_completes_and_random_key_ignored():
    _set_keys(None)
    reset_system()
    status, payload = handle_task(_plain_task(), api_key="random-key-nobody-set")
    assert status == 200, payload
    assert payload["status"] == "completed", payload
    assert payload["growth_count"] == 1, payload


def test_keys_configured_missing_key_halts_at_door():
    _set_keys(ALICE)
    assert keys_configured() is True
    reset_system()
    status, payload = handle_task(_plain_task())
    assert status == 401, payload
    assert payload["status"] == "halted", payload
    assert payload["halted_at"] == "key", payload
    assert "no API key was given" in payload["why"], payload
    assert payload["growth_count"] == 0, payload
    assert payload["resolves_run"] == 0, payload
    assert payload["mirror_passes_run"] == 0, payload
    assert payload["answer"] == "", payload


def test_keys_configured_wrong_key_halts_at_door():
    _set_keys(ALICE)
    reset_system()
    status, payload = handle_task(_plain_task(), api_key=WRONG)
    assert status == 401, payload
    assert payload["status"] == "halted", payload
    assert payload["halted_at"] == "key", payload
    assert "does not match" in payload["why"], payload
    assert payload["growth_count"] == 0, payload


def test_keys_configured_right_key_completes():
    _set_keys(f"{ALICE}, {BOB}")
    reset_system()
    status, payload = handle_task(_plain_task(), api_key=BOB)
    assert status == 200, payload
    assert payload["status"] == "completed", payload
    assert payload["growth_count"] == 1, payload
    assert is_valid_key(ALICE) is True
    assert is_valid_key(WRONG) is False


def test_key_in_body_field_is_picked_up():
    _set_keys(ALICE)
    reset_system()
    body = _plain_task()
    body["api_key"] = ALICE
    status, payload = handle_task(body)
    assert status == 200, payload
    assert payload["status"] == "completed", payload
    reset_system()
    body = _plain_task()
    body["api_key"] = WRONG
    status, payload = handle_task(body)
    assert status == 401, payload
    assert payload["halted_at"] == "key", payload


def test_blank_key_counts_as_missing():
    _set_keys(ALICE)
    reset_system()
    status, payload = handle_task(_plain_task(), api_key="   ")
    assert status == 401, payload
    assert "no API key was given" in payload["why"], payload
    status, payload = handle_task(_plain_task(), api_key="")
    assert status == 401, payload


def test_identity_stays_public():
    _set_keys(ALICE)
    reset_system()
    payload = identity_payload()
    assert payload["agent"] == "BWFP", payload
    assert payload["version"] == "bwfp-live-2026-12-20-incident-tool-fix", payload
    _set_keys(None)


TESTS = [
    test_no_keys_configured_gate_is_open,
    test_no_keys_configured_task_completes_and_random_key_ignored,
    test_keys_configured_missing_key_halts_at_door,
    test_keys_configured_wrong_key_halts_at_door,
    test_keys_configured_right_key_completes,
    test_key_in_body_field_is_picked_up,
    test_blank_key_counts_as_missing,
    test_identity_stays_public,
]


def main():
    passed = 0
    try:
        for test in TESTS:
            test()
            passed += 1
            print(f"PASS {test.__name__}")
        print(f"\n{passed}/{len(TESTS)} tests passed.")
    finally:
        _set_keys(None)


if __name__ == "__main__":
    main()
