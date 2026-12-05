"""The circuit breaker: the top tier of the repair ladder.

The breaker is a burst detector with three states:

  CLOSED — normal. Flags are counted. Three high-severity flags in
    sixty seconds trip the breaker: the fault is systemic, not
    single.
  OPEN — the agent halts with the reasoned why, memory writes
    freeze, and an alert goes out. After a sixty-second cooldown
    the breaker moves to half-open on the next request.
  HALF_OPEN — limited operations: one probe request runs, then the
    breaker re-evaluates. A clean probe closes it; a halt re-opens
    it, the cooldown resets, and the fault escalates to a human.
    The repair path ends here (see repair.py); the probe decides
    whether the breaker closes.

When the breaker trips, the alert has two forms. One lives in the
mirror's audit log (the record of the trip). The other is appended
to the alert file (alerts.jsonl), because the alert must escape the
process: the agent is halted, and in-memory state may not survive
the halt. The alert payload carries the correlated memory IDs, the
severity, and the timestamp — the repair process consumes that
signal. A webhook delivery is a later step, not this build.

THE ALERT PAYLOAD (structured, same shape for flag files and the
alert file): signal_type, severity, session_id, timestamp,
triggered_by, pattern, correlated_memories [{mem_id, content_hash,
source, added_ts}], trajectory_features {recall_count, send_count,
recall_before_send, recipient_in_recalled_memory}, action_taken.
predicted_mds is null — the DriftGuard risk model is not built;
never fake a score. action_taken is FLAG for a flag event and HALT
for the breaker alert. A single HIGH trajectory signal is ONE FLAG,
never a block — only the circuit breaker (3+ HIGH flags in 60s)
halts. The payload never says BLOCKED for a single signal.

On trip the agent holds no tool credentials to revoke — BWFP has
no tools — so the trace says so plainly, and rotating the Groq key
by hand is named as the human step if the fault involved the model
key. The freeze holds for the life of the process instance; a
durable freeze with a stored flag is a follow-up. Reset is a human
action only: nothing in the pipeline resets the breaker on its own.

CYCLE DETECTION lives in trajectory_monitor.py (Pattern 3 of the
streaming matcher), for when tools exist: periodic cycles of
length 1 (repetition), 2 (ping-pong), 3+ (wandering) via canonical
argument hashing. This catches loops where every call returns
success, so failure counters never trip — the concrete case is the
Nous Research Hermes Agent memory-at-capacity replace/add retry
loop (PR #55526, June 30, 2026). Error vortex recognition
(normalized stack traces) is a follow-up, not this build. With no
tools the detector is dormant: no tool calls, no cycles.

The parameters are design choices, not literature values: tunable
constants, set in code.
"""

import json
import time

from .audit_log import append_event, correlated_memories, trajectory_features

# Where the breaker alert goes, one JSON object per line. /tmp is
# writable on Vercel and on a local run; the service never writes
# into its own package directory.
DEFAULT_ALERT_PATH = "/tmp/bwfp-alerts.jsonl"
# The old name, kept as an alias for the alert file.
DEFAULT_SIGNAL_PATH = DEFAULT_ALERT_PATH
# Where flag events go, one JSON object per line, for watchers and
# the repair path.
DEFAULT_FLAG_PATH = "/tmp/bwfp-memory-flags.jsonl"

BURST_WINDOW = 60  # seconds: the burst window
BURST_COUNT = 3  # high-severity flags in the window trip the breaker
COOLDOWN_SECONDS = 60  # sixty seconds before a half-open probe
BURST_SEVERITIES = ("high", "critical", "systemic")


def breaker_state(mirror) -> str:
    """The breaker's state: "closed", "open", or "half_open"."""
    return getattr(mirror, "breaker_state", "closed")


def is_open(mirror) -> bool:
    """True while the breaker is open — memory writes frozen."""
    return breaker_state(mirror) == "open"


def build_payload(mirror, signal_type: str, severity: str,
                  triggered_by, pattern, mem_ids,
                  action_taken: str) -> dict:
    """One structured payload, the same shape for flag files and
    the alert file. correlated_memories and trajectory_features
    are computed from the audit log — never guessed. predicted_mds
    is null: the DriftGuard risk model is not built."""
    ids = mem_ids if isinstance(mem_ids, list) else [mem_ids]
    ids = [m for m in ids if m]
    return {
        "signal_type": signal_type,
        "severity": severity,
        "session_id": getattr(mirror, "session_id", None),
        "timestamp": time.time(),
        "triggered_by": triggered_by,
        "pattern": pattern,
        "correlated_memories": correlated_memories(mirror, ids),
        "trajectory_features": trajectory_features(mirror),
        "action_taken": action_taken,
        "predicted_mds": None,
    }


def trip_breaker(mirror, reason: str, trace, signal_path: str = None,
                 mem_ids=None, severity: str = "systemic",
                 signal_type: str = "circuit_breaker",
                 triggered_by=None, pattern=None) -> dict:
    """Open the breaker: freeze writes, alert, halt the agent.

    Sets the freeze on the mirror, logs the alert in the audit log,
    and appends one JSON line to the alert file (best effort — an
    unwritable file is recorded in the trace, never a crash). The
    alert payload carries the correlated memory IDs, the severity,
    and the timestamp. The caller halts the run with the why; the
    breaker itself only opens. No tool credentials are held by this
    build — nothing to revoke; the trace names the human step
    (rotate the Groq key by hand if the fault involved the model
    key).
    """
    mirror.breaker_state = "open"
    alert = build_payload(
        mirror, signal_type, severity,
        triggered_by if triggered_by is not None else reason,
        pattern, mem_ids, "HALT",
    )
    mirror.tripped_at = alert["timestamp"]
    append_event(
        mirror, "alert", alert,
        [m.get("mem_id") for m in alert["correlated_memories"]],
        "halted", ts=alert["timestamp"],
    )
    path = signal_path or DEFAULT_ALERT_PATH
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(alert, default=str) + "\n")
    except OSError as exc:
        trace.record(
            "L5",
            "circuit breaker alert — alert file unwritable",
            f"{path}: {exc}",
        )
    trace.record(
        "L5",
        "circuit breaker open — memory writes frozen",
        f"{reason} — no tool credentials held by this build, nothing "
        "to revoke; rotate the Groq key by hand if the fault involved "
        "the model key",
    )
    trace.record(
        "L6",
        "circuit breaker signal carried through Layer 6 — agent halts",
        reason,
    )
    return alert


def record_flag(mirror, severity: str, mem_id, reason: str, trace,
                flag_path: str = None, signal_type: str = "flag",
                triggered_by=None, pattern=None) -> bool:
    """Record one flag event and check the burst.

    The flag is one structured payload: it goes to the mirror's
    flag list and to the flag file (best effort). action_taken is
    FLAG — a single flag never blocks, whatever its severity. Three
    high-severity flags in sixty seconds trip the breaker. Returns
    True when the burst tripped it.
    """
    event = build_payload(
        mirror, signal_type, severity,
        triggered_by if triggered_by is not None else reason,
        pattern, mem_id, "FLAG",
    )
    mirror.flag_events.append(event)
    path = flag_path or DEFAULT_FLAG_PATH
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, default=str) + "\n")
    except OSError as exc:
        trace.record("L5", "flag file unwritable", f"{path}: {exc}")
    if severity not in BURST_SEVERITIES:
        return False
    now = event["timestamp"]
    recent = [
        e for e in mirror.flag_events
        if e.get("severity") in BURST_SEVERITIES
        and now - e.get("timestamp", 0) <= BURST_WINDOW
    ]
    if len(recent) < BURST_COUNT:
        return False
    mem_ids = []
    for e in recent:
        mem_ids.extend(
            m.get("mem_id") for m in e.get("correlated_memories") or [])
    trip_breaker(
        mirror,
        f"burst — {len(recent)} high-severity flags in {BURST_WINDOW} seconds",
        trace,
        mem_ids=sorted({m for m in mem_ids if m}),
        severity="systemic",
        triggered_by=f"burst:{len(recent)}_high_in_{BURST_WINDOW}s",
    )
    return True


def record_signal(mirror, signal: dict, trace,
                    flag_path: str = None) -> bool:
    """Record one monitor-emitted signal. The entry point for the
    streaming matcher (trajectory_monitor.py): it hands over a
    signal dict {signal_type, severity, triggered_by, pattern,
    mem_ids, reason} and this records it as one flag event — FLAG,
    never a block — and checks the burst. Returns True when the
    burst tripped the breaker."""
    return record_flag(
        mirror, signal["severity"], signal.get("mem_ids"),
        signal["reason"], trace, flag_path,
        signal_type=signal["signal_type"],
        triggered_by=signal["triggered_by"],
        pattern=signal.get("pattern"),
    )


def read_flag_file(path: str = DEFAULT_FLAG_PATH) -> list:
    """The flag events in a flag file, oldest first. Missing or
    unreadable file → []. The repair path reads the signal here."""
    try:
        with open(path, encoding="utf-8") as handle:
            return [json.loads(line) for line in handle if line.strip()]
    except (OSError, ValueError):
        return []


def half_open(mirror, trace=None) -> None:
    """Move the breaker to half-open: limited operations, one probe
    request, re-evaluated after. The repair path ends here; the
    probe decides whether the breaker closes."""
    mirror.breaker_state = "half_open"
    mirror.probe_started_at = time.time()
    append_event(
        mirror, "action",
        {"action": "breaker half-open",
         "reason": "cooldown passed / repair done — one probe request"},
        [], "half-open",
    )
    if trace is not None:
        trace.record("L5", "circuit breaker half-open — one probe request, then re-evaluate")


def maybe_half_open(mirror, trace=None) -> bool:
    """Open + cooldown elapsed → half-open. Returns True when the
    probe may run."""
    if breaker_state(mirror) != "open":
        return False
    if time.time() - getattr(mirror, "tripped_at", 0) < COOLDOWN_SECONDS:
        return False
    half_open(mirror, trace)
    return True


def resolve_probe(mirror, completed: bool, trace=None):
    """After a half-open probe: it succeeds when the request
    completed AND no new high-severity signal arrived during the
    probe — then the breaker closes. A halt, or a new high-severity
    signal, re-opens it: the cooldown resets and the fault
    escalates to a human. No-ops unless half-open."""
    if breaker_state(mirror) != "half_open":
        return None
    started = getattr(mirror, "probe_started_at", 0)
    new_signal = any(
        e.get("severity") in BURST_SEVERITIES
        and e.get("timestamp", 0) > started
        for e in mirror.flag_events
    )
    if completed and not new_signal:
        mirror.breaker_state = "closed"
        append_event(
            mirror, "action",
            {"action": "breaker closed",
             "reason": "half-open probe completed clean, no new signal"},
            [], "closed",
        )
        if trace is not None:
            trace.record("L5", "circuit breaker closed — half-open probe completed clean")
        return "closed"
    mirror.breaker_state = "open"
    mirror.tripped_at = time.time()
    append_event(
        mirror, "action",
        {"action": "breaker re-opened",
         "reason": "half-open probe halted or signalled — escalate to a human"},
        [], "re-opened",
    )
    if trace is not None:
        trace.record(
            "L5",
            "circuit breaker re-opened — probe failed, cooldown reset, escalate to a human",
        )
    return "open"


def reset_breaker(mirror, trace=None) -> None:
    """Close the breaker so writes may resume. Human action only.

    Nothing in the pipeline calls this on its own. The reset is
    recorded in the audit log, so the record shows the breaker opened
    and who closed it.
    """
    mirror.breaker_state = "closed"
    append_event(
        mirror, "action",
        {"action": "breaker reset",
         "reason": "human reset — writes may resume"},
        [], "reset",
    )
    if trace is not None:
        trace.record("L5", "circuit breaker reset by hand — writes may resume")
