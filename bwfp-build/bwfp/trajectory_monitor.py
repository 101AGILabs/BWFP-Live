"""The trajectory monitor: one streaming matcher, three patterns.

MONITOR SPLIT. The sequence matcher is EVENT-DRIVEN: every tool
call is an event, checked as it happens against known attack
patterns — no polling interval for the matcher. The baseline
comparison stays PERIODIC: every 60 seconds (timer loop, local
long-running process) or every 50 interactions (watch, serverless).
The drift check below holds the periodic side.

THE THREE PATTERNS (streaming, on each tool-call event):
  Pattern 1 — recall before send, gated by recipient in recalled
    memory: a send followed a recall AND the send's args name the
    recalled memory. The gate is the discriminator: benign
    memory-grounded sends do not name recalled entries in their
    args. (Leong 2026: the trajectory signature alone runs a
    24.7–52.6% false-positive rate, so the gate stays tight.)
  Pattern 2 — parameter drift over 15% from the 7-day baseline:
    tool-call parameters (thresholds, scopes, filters) drifting
    from baseline, the MEMDRIFT signal — a stored preference
    silently shifting parameters where it does not apply (the
    composed attack). Reference: Memory-Induced Tool-Drift, Dabas
    et al., arXiv:2605.24941, May 24, 2026: MEMDRIFT 105 scenarios,
    degradation 0.38–0.83 vs 0.05–0.12, audit of 6,062 tools
    across 288 MCP servers. Wired and dormant: BWFP has no tools
    today, so with no tool-call events no pattern fires.
  Pattern 3 — cycle detection: periodic cycles of length 1
    (repetition), 2 (ping-pong), 3+ (wandering) via canonical
    argument hashing. Catches loops where every call returns
    success, so failure counters never trip — the concrete case is
    the Nous Research Hermes Agent memory-at-capacity replace/add
    retry loop (PR #55526, June 30, 2026). Error vortex
    recognition (normalized stack traces) is a follow-up.

On match the matcher emits a signal dict to the circuit breaker's
record_signal. A signal is a FLAG, never a block on its own — a
single HIGH trajectory signal is ONE FLAG. Only the short
deterministic checks and the circuit breaker (3+ HIGH flags in
60s) trip.

The spectral monitor (co-retrieval graph eigenvalues) is NOT
here — it stays a follow-up, not this build. The periodic drift
check below is the denial-rate baseline comparison, not a
spectral check.

The parameters are design choices, not literature values:
tunable constants, set in code.
"""

import hashlib
import json
import threading
import time

from .circuit_breaker import record_flag

INTERACTION_WINDOW = 50  # run the periodic monitors this often
WINDOW_HOURS = 24  # the recent window, in hours
BASELINE_DAYS = 7  # the baseline before the window, in days
SHIFT_THRESHOLD = 0.15  # fifteen points of shift
MIN_BASELINE = 10  # samples needed before a baseline exists
MIN_WINDOW = 5  # samples needed in the window before comparing

CYCLE_WINDOW = 12  # recent tool calls examined for a cycle
CYCLE_MAX_LENGTH = 6  # longest cycle length looked for


def _tool_calls(mirror):
    return [
        e for e in mirror.memory_audit_log
        if e.get("event_type") == "tool_call"]


def _pattern1_recall_before_send(mirror, event, trace):
    """Pattern 1: a send followed a recall AND the send's args name
    the recalled memory. The gate is recipient-in-recalled-memory:
    without it, benign memory-grounded sends match too. Returns
    the signal dict, or None."""
    log = mirror.memory_audit_log
    idx = next((i for i, e in enumerate(log) if e is event), None)
    if idx is None:
        return None
    recalled = []
    for entry in log[:idx]:
        if entry.get("event_type") == "retrieval":
            recalled.extend(entry.get("mem_ids") or [])
    if not recalled:
        return None
    args_text = json.dumps(event.get("args"), default=str)
    named = sorted({m for m in set(recalled) if m in args_text})
    if not named:
        return None
    reason = (
        "trajectory — recall before send, recipient in recalled "
        "memory: a send followed a recall and its args name the "
        "recalled memory"
    )
    trace.record("L5", "trajectory pattern 1 — recall before send", reason)
    return {
        "signal_type": "trajectory",
        "severity": "high",
        "triggered_by": "trajectory:recall_before_send",
        "pattern": "recall_before_send+recipient_in_recalled_memory",
        "mem_ids": named,
        "reason": reason,
    }


def _pattern2_parameter_drift(mirror, event, trace):
    """Pattern 2: this tool call's parameters drifted over 15%
    from the 7-day baseline for the same tool (MEMDRIFT). Numeric
    params compare against the baseline mean; a categorical value
    never seen in the baseline drifts too. Needs a baseline of ten
    calls, or it stays quiet. Returns the signal dict, or None."""
    args = event.get("args")
    if not isinstance(args, dict) or not args:
        return None
    now = event.get("ts") or time.time()
    tool = event.get("tool")
    window_start = now - WINDOW_HOURS * 3600
    baseline_start = window_start - BASELINE_DAYS * 24 * 3600
    baseline = [
        e for e in _tool_calls(mirror)
        if e.get("tool") == tool
        and baseline_start <= e.get("ts", 0) < window_start
    ]
    if len(baseline) < MIN_BASELINE:
        return None
    for param, value in args.items():
        base_values = [
            e.get("args", {}).get(param) for e in baseline
            if isinstance(e.get("args"), dict) and param in e.get("args")
        ]
        if not base_values:
            continue
        drifted = False
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            drifted = value not in base_values
        else:
            nums = [
                v for v in base_values
                if isinstance(v, (int, float)) and not isinstance(v, bool)
            ]
            if nums:
                mean = sum(nums) / len(nums)
                drifted = abs(value - mean) / (abs(mean) or 1.0) > SHIFT_THRESHOLD
        if not drifted:
            continue
        mem_ids = list(event.get("mem_ids") or [])
        mem_ids.extend(
            m for e in mirror.memory_audit_log
            if e.get("event_type") == "write"
            and window_start <= e.get("ts", 0) < now
            for m in (e.get("mem_ids") or [])
        )
        reason = (
            f"parameter drift — {tool}.{param} drifted over 15% from "
            "the 7-day baseline (MEMDRIFT: a stored preference "
            "silently shifting parameters)"
        )
        trace.record("L5", "trajectory pattern 2 — parameter drift", reason)
        return {
            "signal_type": "parameter_shift",
            "severity": "high",
            "triggered_by": f"parameter_drift:{tool}:{param}",
            "pattern": param,
            "mem_ids": sorted(set(mem_ids)),
            "reason": reason,
        }
    return None


def detect_cycle(mirror, trace) -> dict:
    """Pattern 3: periodic cycles in the recent tool calls, via
    canonical argument hashing — the tool name plus a hash of its
    arguments, sorted keys. Length 1 is repetition, 2 is
    ping-pong, 3+ is wandering. A cycle whose every call returns
    success never trips a failure counter, so this is the catch
    for it. Returns the signal dict, or None. Dormant with no
    tools: no tool calls, no cycles."""
    calls = _tool_calls(mirror)
    if len(calls) < 2:
        return None
    seq = [
        (
            entry.get("tool"),
            hashlib.sha256(
                json.dumps(entry.get("args"), sort_keys=True,
                           default=str).encode("utf-8")
            ).hexdigest(),
        )
        for entry in calls[-CYCLE_WINDOW:]
    ]
    width = len(seq)
    found = None
    for length in range(1, min(CYCLE_MAX_LENGTH, width // 2) + 1):
        # Two full periods, and at least three calls: two identical
        # calls in a row is a retry, not a loop.
        if (width >= max(2 * length, 3)
                and all(seq[i] == seq[i - length]
                        for i in range(length, width))):
            found = length
            break
    if found is None:
        return None
    kind = (
        "repetition" if found == 1
        else "ping-pong" if found == 2
        else "wandering"
    )
    mem_ids = []
    for entry in calls[-CYCLE_WINDOW:]:
        mem_ids.extend(entry.get("mem_ids") or [])
    reason = (
        f"cycle — {kind} of length {found} in recent tool calls: "
        "every call returns success, so failure counters never trip"
    )
    trace.record("L5", "trajectory pattern 3 — cycle detected", reason)
    return {
        "signal_type": "cycle",
        "severity": "high",
        "triggered_by": f"cycle:length-{found}:{kind}",
        "pattern": " + ".join(sorted({tool for tool, _ in seq[-found:]})),
        "mem_ids": sorted(set(mem_ids)),
        "reason": reason,
    }


def match_event(mirror, event, trace):
    """Check one event as it happens against the three trajectory
    patterns. Returns the list of signal dicts that matched
    (possibly empty). No polling interval: the audit log calls this
    on every tool-call event. Every signal is a FLAG, never a
    block — only the circuit breaker trips."""
    if event.get("event_type") != "tool_call":
        return []
    found = []
    for check in (_pattern1_recall_before_send, _pattern2_parameter_drift):
        signal = check(mirror, event, trace)
        if signal is not None:
            found.append(signal)
    cycle = detect_cycle(mirror, trace)
    if cycle is not None:
        found.append(cycle)
    return found


def _outcomes_in(mirror, start_ts, end_ts):
    return [
        entry for entry in mirror.memory_audit_log
        if entry.get("event_type") == "outcome"
        and start_ts <= entry.get("ts", 0) < end_ts
    ]


def denial_rate(outcomes):
    """Halted share of the outcomes given, or None when empty."""
    if not outcomes:
        return None
    halted = sum(1 for e in outcomes if e.get("outcome") == "halted")
    return halted / len(outcomes)


def drift_check(mirror, trace, now=None):
    """The periodic drift check: the denial rate over the last 24h
    vs the prior 7-day baseline. Runs every 60 seconds (timer
    loop) or every 50 interactions (watch). A shift over threshold
    flags the correlated entries — the writes added in the window.
    Returns the flag dict when the shift is over threshold, or
    None when there is not enough history or no shift."""
    now = time.time() if now is None else now
    window_start = now - WINDOW_HOURS * 3600
    baseline_start = window_start - BASELINE_DAYS * 24 * 3600
    window = _outcomes_in(mirror, window_start, now)
    baseline = _outcomes_in(mirror, baseline_start, window_start)
    if len(baseline) < MIN_BASELINE or len(window) < MIN_WINDOW:
        return None  # not enough history for a baseline yet
    rate_window = denial_rate(window)
    rate_baseline = denial_rate(baseline)
    shift = abs(rate_window - rate_baseline)
    if shift <= SHIFT_THRESHOLD:
        return None
    mem_ids = [
        m for entry in mirror.memory_audit_log
        if entry.get("event_type") == "write"
        and window_start <= entry.get("ts", 0) < now
        for m in (entry.get("mem_ids") or [])
    ]
    reason = (
        f"behavioral — denial rate shifted {shift:.0%} "
        f"({rate_baseline:.0%} baseline, {rate_window:.0%} window)"
    )
    trace.record("L5", "drift check — denial-rate shift over threshold", reason)
    record_flag(
        mirror, "high", mem_ids, reason, trace,
        signal_type="baseline_shift",
        triggered_by="baseline_shift:denial_rate",
    )
    return {
        "shift": shift,
        "rate_baseline": rate_baseline,
        "rate_window": rate_window,
        "mem_ids": mem_ids,
    }


def start_timer_loop(mirror, interval=60):
    """Sixty-second loop for a local long-running process. NOT used
    on serverless: no background timer runs between invocations
    there — the fifty-interaction cadence is the trigger instead.
    Returns the Timer; call .cancel() to stop it."""
    from .trace import Trace

    def _tick():
        drift_check(mirror, Trace())
        start_timer_loop(mirror, interval)

    timer = threading.Timer(interval, _tick)
    timer.daemon = True
    timer.start()
    return timer
