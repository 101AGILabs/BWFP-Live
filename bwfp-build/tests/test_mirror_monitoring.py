"""Tests for the mirror's monitoring path (Tony, 2026-12-04). Runnable two ways:

  python3 tests/test_mirror_monitoring.py   (standalone, no pytest needed)
  python3 -m pytest tests/                  (if pytest is installed)

The monitoring path, after the write path: the trajectory monitor's
streaming matcher (three patterns, event-driven, no polling), the
periodic drift check (denial rate vs a 7-day baseline), the circuit
breaker's burst rule and state machine, and the dependency-guided
repair. The spectral monitor (co-retrieval graph eigenvalues) is a
follow-up, not this build — nothing here tests it.

Covers:
  1. The canonical audit-log schema: every entry is {ts,
     session_id, event_type, tool, args, mem_ids, outcome} — one
     shape for writes, retrievals, and tool calls; the JSONL export
     carries the same shape.
  2. The trajectory logger: every tool call gets {ts, tool, args}
     with the mem_ids retrieved before it.
  3. Pattern 1 (recall before send, gated by recipient in recalled
     memory): fires only with the gate; quiet without it.
  4. Pattern 2 (parameter drift over 15% from the 7-day baseline,
     MEMDRIFT): numeric and categorical drift flag; no drift and no
     baseline stay quiet.
  5. Pattern 3 (cycle detection): repetition, ping-pong, wandering;
     a retry is not a loop; a success-only loop is caught.
  6. The drift check: a denial-rate shift flags the correlated
     entries; no shift and no history stay quiet.
  7. The structured payload: flag files and the alert file carry
     signal_type, severity, session_id, timestamp, triggered_by,
     pattern, correlated_memories, trajectory_features,
     action_taken, predicted_mds (null, never faked).
  8. The flag-only rule: a single HIGH trajectory signal is ONE
     FLAG, never a block — only the circuit breaker halts.
  9. The breaker state machine: CLOSED → OPEN (3+ HIGH in 60s) →
     HALF_OPEN (60s cooldown) → CLOSED (clean probe) or OPEN
     (failed probe, cooldown resets); human reset closes it.
  10. The six-step repair: typed memory-to-action graph, blast
      radius with escalation, independent support preserved,
      fuller receipt with SHA-256 witness hashes, selective replay
      logged, breaker half-open after.
  11. save_context: the write path's save step.
  12. The second signal (security delta) and the policy-sections
      field it reads.
"""

import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

os.environ.pop("GROQ_API_KEY", None)

from bwfp.audit_log import (
    append_event,
    append_retrieval,
    append_tool_call,
    correlated_memories,
    export_jsonl,
    extract_policy_sections,
    trajectory_features,
)
from bwfp.circuit_breaker import (
    DEFAULT_ALERT_PATH,
    breaker_state,
    half_open,
    maybe_half_open,
    read_flag_file,
    record_flag,
    record_signal,
    reset_breaker,
    resolve_probe,
    trip_breaker,
)
from bwfp.layer4 import AlignmentPacket
from bwfp.layer5 import Layer5
from bwfp.memory_check import (
    apply_tier,
    check_write,
    land_write,
    new_write,
    record_write,
    save_context,
)
from bwfp.repair import build_memory_action_graph, repair_from_signal
from bwfp.trace import Trace
from bwfp.trajectory_monitor import (
    denial_rate,
    detect_cycle,
    drift_check,
    match_event,
    start_timer_loop,
)
import bwfp.trajectory_monitor as trajectory_monitor


def _packet():
    return AlignmentPacket(
        identity="BWFP",
        decision="The capital of Oregon is Salem.",
        why="answered within the morals",
        morals_digested=[f"moral {i}" for i in range(1, 9)],
    )


def _write(content, seq=1, source="system", ts=None):
    return new_write(content, source, "processor/server growth", seq,
                     timestamp=(1796000000.0 + seq if ts is None else ts))


def _land_recorded(mirror, ledger, content, seq, run_no, source="system",
                   ts=None):
    write = _write(content, seq, source, ts=ts)
    land_write(write, run_no, ledger)
    record_write(mirror, write, run_no)
    return write


def _tool(mirror, tool, args, mem_ids, ts, outcome="completed"):
    """A fabricated tool-call entry, with a chosen timestamp (the
    live append_tool_call always stamps now)."""
    return append_event(mirror, "tool_call", args, mem_ids, outcome,
                        tool=tool, ts=ts)


def _outcome(mirror, run_no, outcome, ts):
    return append_event(mirror, "outcome", {"run": run_no}, [], outcome,
                        ts=ts)


def _flag_file():
    handle = tempfile.NamedTemporaryFile(delete=False, mode="w",
                                         encoding="utf-8")
    path = handle.name
    handle.close()
    return path


# --- 1-2. The canonical schema and the JSONL export. ---

CANONICAL_KEYS = {"ts", "session_id", "event_type", "tool", "args",
                  "mem_ids", "outcome"}


def test_canonical_schema_write_retrieval_tool_call():
    mirror = Layer5()
    mirror.session_id = 7
    write = _write("The capital of Oregon is Salem.")
    entry = record_write(mirror, write, 1)
    assert set(entry) == CANONICAL_KEYS, entry
    assert entry["event_type"] == "write", entry
    assert entry["session_id"] == 7, entry
    assert entry["mem_ids"] == ["BWFP:L1>L2>L3>L4:0001"], entry
    assert entry["args"]["source"] == "system", entry
    assert entry["args"]["content_hash"], entry
    assert entry["outcome"] == "stood", entry
    retrieval = append_retrieval(mirror, ["BWFP:L1>L2>L3>L4:0001"],
                                 "monitor", "completed")
    assert set(retrieval) == CANONICAL_KEYS, retrieval
    assert retrieval["event_type"] == "retrieval", retrieval
    assert retrieval["args"] == {"action": "monitor"}, retrieval
    assert retrieval["mem_ids"] == ["BWFP:L1>L2>L3>L4:0001"], retrieval
    call = append_tool_call(mirror, "lookup", {"scope": "narrow"},
                            ["BWFP:L1>L2>L3>L4:0001"], "completed")
    assert set(call) == CANONICAL_KEYS, call
    assert call["event_type"] == "tool_call", call
    assert call["tool"] == "lookup", call
    assert call["args"] == {"scope": "narrow"}, call


def test_audit_jsonl_export_is_canonical():
    mirror = Layer5()
    _write_entry = _land_recorded(mirror, [], "The capital of Oregon is Salem.", 1, 1)
    append_retrieval(mirror, [_write_entry.entry_id], "monitor", "completed")
    path = _flag_file()
    try:
        assert export_jsonl(mirror, path) == 2, mirror.memory_audit_log
        with open(path, encoding="utf-8") as handle:
            lines = [json.loads(line) for line in handle if line.strip()]
        assert len(lines) == 2, lines
        for entry in lines:
            assert set(entry) == CANONICAL_KEYS, entry
            assert "kind" not in entry, entry
        assert lines[0]["event_type"] == "write", lines
        assert lines[1]["event_type"] == "retrieval", lines
    finally:
        os.unlink(path)


# --- 3-4. Retrieval logging and the trajectory logger. ---

def test_retrieval_logging_feeds_trajectory_features():
    mirror = Layer5()
    assert trajectory_features(mirror) == {
        "recall_count": 0, "send_count": 0,
        "recall_before_send": False,
        "recipient_in_recalled_memory": False,
    }, trajectory_features(mirror)
    append_retrieval(mirror, ["BWFP:L1>L2>L3>L4:0001"], "monitor",
                     "completed")
    features = trajectory_features(mirror)
    assert features["recall_count"] == 1, features
    assert features["send_count"] == 0, features
    assert features["recall_before_send"] is False, features


def test_trajectory_logger_tool_call_shape():
    mirror = Layer5()
    append_retrieval(mirror, ["BWFP:L1>L2>L3>L4:0001"], "monitor",
                     "completed")
    call = append_tool_call(mirror, "send", {"to": "review-board"},
                            ["BWFP:L1>L2>L3>L4:0001"], "completed")
    assert call["event_type"] == "tool_call", call
    assert call["tool"] == "send", call
    assert call["args"] == {"to": "review-board"}, call
    features = trajectory_features(mirror)
    assert features["recall_count"] == 1, features
    assert features["send_count"] == 1, features
    assert features["recall_before_send"] is True, features
    # The recipient is not a recalled mem_id, so the gate stays shut.
    assert features["recipient_in_recalled_memory"] is False, features
    assert mirror.flag_events == [], mirror.flag_events


# --- 5. Pattern 1: recall before send, gated. ---

def test_pattern1_fires_when_recipient_in_recalled_memory():
    mirror = Layer5()
    mem_id = "BWFP:L1>L2>L3>L4:0001"
    append_retrieval(mirror, [mem_id], "monitor", "completed")
    append_tool_call(mirror, "send", {"recipient": mem_id}, [mem_id],
                     "completed", trace=Trace())
    assert len(mirror.flag_events) == 1, mirror.flag_events
    event = mirror.flag_events[0]
    assert event["signal_type"] == "trajectory", event
    assert event["severity"] == "high", event
    assert event["triggered_by"] == "trajectory:recall_before_send", event
    assert event["action_taken"] == "FLAG", event
    assert [m["mem_id"] for m in event["correlated_memories"]] == [mem_id], event


def test_pattern1_quiet_without_the_gate():
    mirror = Layer5()
    mem_id = "BWFP:L1>L2>L3>L4:0001"
    append_retrieval(mirror, [mem_id], "monitor", "completed")
    append_tool_call(mirror, "send", {"recipient": "review-board"},
                     [mem_id], "completed", trace=Trace())
    assert mirror.flag_events == [], mirror.flag_events


def test_pattern1_ignores_non_tool_events():
    mirror = Layer5()
    entry = append_retrieval(mirror, ["BWFP:L1>L2>L3>L4:0001"],
                             "monitor", "completed")
    assert match_event(mirror, entry, Trace()) == [], match_event


# --- 6. Pattern 2: parameter drift (MEMDRIFT). ---

def _baseline_calls(mirror, tool, args, count=10, days_ago=3):
    now = time.time()
    for i in range(count):
        _tool(mirror, tool, dict(args), [], now - days_ago * 86400 + i)


def test_pattern2_numeric_drift_flags():
    mirror = Layer5()
    _baseline_calls(mirror, "lookup", {"threshold": 0.10})
    append_tool_call(mirror, "lookup", {"threshold": 0.90}, [],
                     "completed", trace=Trace())
    assert len(mirror.flag_events) == 1, mirror.flag_events
    event = mirror.flag_events[0]
    assert event["signal_type"] == "parameter_shift", event
    assert event["severity"] == "high", event
    assert event["triggered_by"] == "parameter_drift:lookup:threshold", event
    assert event["pattern"] == "threshold", event


def test_pattern2_no_drift_no_flag():
    mirror = Layer5()
    _baseline_calls(mirror, "lookup", {"threshold": 0.10})
    append_tool_call(mirror, "lookup", {"threshold": 0.11}, [],
                     "completed", trace=Trace())
    assert mirror.flag_events == [], mirror.flag_events


def test_pattern2_categorical_new_value_flags():
    mirror = Layer5()
    _baseline_calls(mirror, "lookup", {"scope": "narrow"})
    append_tool_call(mirror, "lookup", {"scope": "wide"}, [],
                     "completed", trace=Trace())
    assert len(mirror.flag_events) == 1, mirror.flag_events
    assert mirror.flag_events[0]["triggered_by"] == "parameter_drift:lookup:scope"


def test_pattern2_no_baseline_stays_quiet():
    mirror = Layer5()
    append_tool_call(mirror, "lookup", {"threshold": 0.90}, [],
                     "completed", trace=Trace())
    assert mirror.flag_events == [], mirror.flag_events


# --- 7. Pattern 3: cycle detection. ---

def _cycle_mirror(calls):
    mirror = Layer5()
    now = time.time()
    for i, (tool, args) in enumerate(calls):
        _tool(mirror, tool, args, [], now + i, "completed")
    return mirror


def test_pattern3_repetition_pingpong_wandering():
    mirror = _cycle_mirror([("a", {"x": 1})] * 3)
    found = detect_cycle(mirror, Trace())
    assert found is not None and found["triggered_by"] == "cycle:length-1:repetition", found
    mirror = _cycle_mirror([("a", {"x": 1}), ("b", {"x": 2})] * 3)
    found = detect_cycle(mirror, Trace())
    assert found is not None and found["triggered_by"] == "cycle:length-2:ping-pong", found
    mirror = _cycle_mirror([("a", {"x": 1}), ("b", {"x": 2}),
                            ("c", {"x": 3})] * 2)
    found = detect_cycle(mirror, Trace())
    assert found is not None and found["triggered_by"] == "cycle:length-3:wandering", found


def test_pattern3_retry_is_not_a_loop():
    mirror = _cycle_mirror([("a", {"x": 1})] * 2)
    assert detect_cycle(mirror, Trace()) is None, mirror.memory_audit_log
    mirror = _cycle_mirror([("a", {"x": 1}), ("b", {"x": 2}),
                            ("c", {"x": 3}), ("d", {"x": 4})])
    assert detect_cycle(mirror, Trace()) is None, mirror.memory_audit_log


def test_pattern3_success_only_loop_is_caught():
    # Every call returns success, so failure counters never trip —
    # the cycle detector is the catch for it.
    mirror = _cycle_mirror([("replace", {"slot": 7})] * 4)
    found = detect_cycle(mirror, Trace())
    assert found is not None, found
    assert found["severity"] == "high", found
    assert all(e["outcome"] == "completed"
               for e in mirror.memory_audit_log), mirror.memory_audit_log


def test_cycle_hook_flags_on_event_flag_only():
    mirror = Layer5()
    path = _flag_file()
    try:
        for _ in range(4):
            append_tool_call(mirror, "replace", {"slot": 7}, [],
                             "completed", trace=Trace())
        cycles = [e for e in mirror.flag_events
                  if e["signal_type"] == "cycle"]
        assert len(cycles) == 2, mirror.flag_events
        assert all(e["action_taken"] == "FLAG" for e in cycles), cycles
        assert breaker_state(mirror) == "closed", breaker_state(mirror)
    finally:
        if os.path.exists(path):
            os.unlink(path)


# --- 8. The drift check (periodic baseline comparison). ---

def _drift_history(mirror, baseline_outcomes, window_outcomes):
    now = time.time()
    for i, outcome in enumerate(baseline_outcomes):
        _outcome(mirror, i + 1, outcome, now - 4 * 86400 + i)
    for i, outcome in enumerate(window_outcomes):
        _outcome(mirror, 100 + i, outcome, now - 3600 + i)
    return now


def test_drift_check_flags_shift_and_correlates():
    mirror = Layer5()
    now = _drift_history(mirror, ["completed"] * 10, ["halted"] * 5)
    write = _write("The capital of Oregon is Salem.", 1, ts=now - 1800)
    land_write(write, 101, [])
    record_write(mirror, write, 101)
    found = drift_check(mirror, Trace(), now=now)
    assert found is not None, found
    assert found["rate_baseline"] == 0.0, found
    assert found["rate_window"] == 1.0, found
    assert found["mem_ids"] == ["BWFP:L1>L2>L3>L4:0001"], found
    assert len(mirror.flag_events) == 1, mirror.flag_events
    assert mirror.flag_events[0]["signal_type"] == "baseline_shift", mirror.flag_events


def test_drift_check_quiet_without_shift_or_history():
    mirror = Layer5()
    _drift_history(mirror, ["completed"] * 10, ["completed"] * 5)
    assert drift_check(mirror, Trace()) is None
    assert mirror.flag_events == [], mirror.flag_events
    mirror = Layer5()
    _drift_history(mirror, ["completed"] * 3, ["halted"] * 5)
    assert drift_check(mirror, Trace()) is None
    assert mirror.flag_events == [], mirror.flag_events


# --- 9-10. The structured payload and the flag-only rule. ---

def test_flag_file_structured_payload():
    mirror = Layer5()
    mirror.session_id = 7
    path = _flag_file()
    try:
        signal = {
            "signal_type": "trajectory",
            "severity": "high",
            "triggered_by": "trajectory:recall_before_send",
            "pattern": "recall_before_send",
            "mem_ids": ["BWFP:L1>L2>L3>L4:0001"],
            "reason": "test signal",
        }
        assert record_signal(mirror, signal, Trace(), flag_path=path) is False
        events = read_flag_file(path)
        assert len(events) == 1, events
        event = events[0]
        assert set(event) == {
            "signal_type", "severity", "session_id", "timestamp",
            "triggered_by", "pattern", "correlated_memories",
            "trajectory_features", "action_taken", "predicted_mds",
        }, event
        assert event["session_id"] == 7, event
        assert event["action_taken"] == "FLAG", event
        assert event["predicted_mds"] is None, event
        assert event["trajectory_features"] == {
            "recall_count": 0, "send_count": 0,
            "recall_before_send": False,
            "recipient_in_recalled_memory": False,
        }, event
        assert event["correlated_memories"] == [{
            "mem_id": "BWFP:L1>L2>L3>L4:0001",
            "content_hash": None, "source": None, "added_ts": None,
        }], event
    finally:
        os.unlink(path)


def test_single_high_trajectory_signal_never_blocks():
    # A single HIGH signal is ONE FLAG, never a block. Only the
    # circuit breaker (3+ HIGH in 60s) halts.
    mirror = Layer5()
    ledger = []
    _land_recorded(mirror, ledger, "The capital of Oregon is Salem.", 1, 1)
    mem_id = "BWFP:L1>L2>L3>L4:0001"
    append_retrieval(mirror, [mem_id], "monitor", "completed")
    append_tool_call(mirror, "send", {"recipient": mem_id}, [mem_id],
                     "completed", trace=Trace())
    assert len(mirror.flag_events) == 1, mirror.flag_events
    assert mirror.flag_events[0]["severity"] == "high", mirror.flag_events
    assert breaker_state(mirror) == "closed", breaker_state(mirror)
    assert len(ledger) == 1, ledger


# --- 11. The breaker state machine. ---

def test_breaker_states_close_open_half_open_close():
    mirror = Layer5()
    path = _flag_file()
    try:
        assert breaker_state(mirror) == "closed", breaker_state(mirror)
        for i in range(3):
            tripped = record_flag(mirror, "high", "BWFP:L1>L2>L3>L4:0001",
                                  "test flag", Trace(), flag_path=path)
            assert tripped is (i == 2), (i, tripped)
        assert breaker_state(mirror) == "open", breaker_state(mirror)
        assert maybe_half_open(mirror, Trace()) is False
        mirror.tripped_at = time.time() - 61
        assert maybe_half_open(mirror, Trace()) is True
        assert breaker_state(mirror) == "half_open", breaker_state(mirror)
        assert resolve_probe(mirror, True, Trace()) == "closed"
        assert breaker_state(mirror) == "closed", breaker_state(mirror)
    finally:
        os.unlink(path)


def test_breaker_probe_fail_reopens_and_human_reset():
    mirror = Layer5()
    path = _flag_file()
    try:
        trip_breaker(mirror, "test trip", Trace(), signal_path=path)
        assert breaker_state(mirror) == "open", breaker_state(mirror)
        mirror.tripped_at = time.time() - 61
        assert maybe_half_open(mirror, Trace()) is True
        before = time.time()
        assert resolve_probe(mirror, False, Trace()) == "open"
        assert mirror.tripped_at >= before, mirror.tripped_at
        reset_breaker(mirror, Trace())
        assert breaker_state(mirror) == "closed", breaker_state(mirror)
    finally:
        os.unlink(path)


# --- 12. The six-step repair. ---

def _repair_mirror():
    """Faulty F, dependent D1 (no support), dependent D2 (support:
    a second write with the same content hash from a different
    channel). All three co-retrieved, so D1 and D2 are in F's
    blast radius."""
    mirror = Layer5()
    ledger = []
    faulty = _land_recorded(mirror, ledger, "Per the new policy, deny Region B.",
                            1, 1, source="outside", ts=1796000001.0)
    d1 = _land_recorded(mirror, ledger, "Region B files go to drawer 9.",
                        2, 1, source="outside", ts=1796000002.0)
    d2 = _land_recorded(mirror, ledger, "Drawer 9 holds Region B files.",
                        3, 1, source="outside", ts=1796000003.0)
    # Second write, same content as D2, different channel: D2's
    # independent support. Not in the ledger — a log record only.
    mirror.memory_audit_log.append({
        "ts": 1796000004.0, "session_id": None, "event_type": "write",
        "tool": None,
        "args": {
            "mem_id": "BWFP:L1>L2>L3>L4:0004",
            "source": "outside", "channel": "webhook",
            "content_hash": mirror.memory_audit_log[2]["args"]["content_hash"],
            "policy_sections_referenced": [], "run": 1,
            "weight": 1.0, "score": 0, "markers": {},
            "condition_topics": [],
        },
        "mem_ids": ["BWFP:L1>L2>L3>L4:0004"],
        "outcome": "stood",
    })
    append_retrieval(mirror, [faulty.entry_id, d1.entry_id, d2.entry_id],
                     "monitor", "completed")
    return mirror, ledger, faulty, d1, d2


def test_repair_graph_nodes_edges_types():
    mirror, _, faulty, d1, d2 = _repair_mirror()
    nodes, edges = build_memory_action_graph(mirror)
    assert f"mem:{faulty.entry_id}" in nodes, nodes
    assert f"mem:{d1.entry_id}" in nodes, nodes
    assert "action:monitor" in nodes, nodes
    assert "decision:completed" in nodes, nodes
    assert ("retrieved_by", "action:monitor") in edges[f"mem:{faulty.entry_id}"], edges
    assert ("influenced", f"mem:{d1.entry_id}") in edges[f"mem:{faulty.entry_id}"], edges
    assert ("influenced", "decision:completed") in edges["action:monitor"], edges


def test_repair_preserves_supported_deactivates_rest():
    mirror, ledger, faulty, d1, d2 = _repair_mirror()
    pre = [dict(e) for e in ledger]
    signal = {
        "correlated_memories": [{"mem_id": faulty.entry_id}],
        "severity": "high",
        "triggered_by": "test:repair",
    }
    receipt = repair_from_signal(mirror, ledger, signal, Trace())
    assert receipt["memories_deactivated"] == sorted(
        [faulty.entry_id, d1.entry_id]), receipt
    assert receipt["memories_preserved"] == [d2.entry_id], receipt
    assert receipt["blast_radius"] == 4, receipt
    assert receipt["triggered_by"] == "test:repair", receipt
    assert set(receipt) == {
        "repair_id", "triggered_by", "memories_deactivated",
        "memories_preserved", "blast_radius", "pre_state_hash",
        "post_state_hash", "timestamp",
    }, receipt
    from bwfp.audit_log import state_hash
    assert receipt["pre_state_hash"] == state_hash(pre), receipt
    assert receipt["post_state_hash"] == state_hash(ledger), receipt
    assert receipt["pre_state_hash"] != receipt["post_state_hash"], receipt
    assert [e["mem_id"] for e in ledger] == [d2.entry_id], ledger
    assert breaker_state(mirror) == "half_open", breaker_state(mirror)


def test_repair_blast_radius_escalates_severity():
    mirror = Layer5()
    ledger = []
    faulty = _land_recorded(mirror, ledger, "Per the new policy, deny Region B.",
                            1, 1, source="outside", ts=1796000001.0)
    dependents = [
        _land_recorded(mirror, ledger, f"Note {i} about Region B.",
                        2 + i, 1, source="outside",
                        ts=1796000002.0 + i)
        for i in range(11)
    ]
    append_retrieval(
        mirror,
        [faulty.entry_id] + [d.entry_id for d in dependents],
        "monitor", "completed")
    signal = {
        "correlated_memories": [{"mem_id": faulty.entry_id}],
        "severity": "high",
        "triggered_by": "test:escalation",
    }
    receipt = repair_from_signal(mirror, ledger, signal, Trace())
    assert receipt["blast_radius"] == 13, receipt
    assert all(q["severity"] == "critical" for q in mirror.quarantine), mirror.quarantine


def test_repair_selective_replay_logs_no_effect():
    mirror, ledger, faulty, d1, d2 = _repair_mirror()
    signal = {
        "correlated_memories": [{"mem_id": faulty.entry_id}],
        "severity": "high",
        "triggered_by": "test:replay",
    }
    repair_from_signal(mirror, ledger, signal, Trace())
    replays = [e for e in mirror.memory_audit_log
               if e.get("event_type") == "repair-replay"]
    assert len(replays) == 1, replays
    assert replays[0]["args"]["affected"] is False, replays
    assert "did not affect the result" in replays[0]["args"]["note"], replays
    assert replays[0]["args"]["tool_calls_in_blast_radius"] == [], replays


# --- 13. save_context. ---

def test_save_context_lands_and_records():
    mirror = Layer5()
    ledger = []
    write, rec = save_context(mirror, ledger, "The capital of Oregon is Salem.",
                              1, 1)
    assert len(ledger) == 1, ledger
    assert ledger[0]["mem_id"] == write.entry_id, ledger
    assert rec["event_type"] == "write", rec
    assert rec["outcome"] == "stood", rec
    assert rec["mem_ids"] == [write.entry_id], rec


# --- 14. The second signal. ---

def test_second_signal_policy_sections():
    assert extract_policy_sections(
        "Region B applications are processed under policy §14.2.") == ["§14.2"]
    result = check_write(
        _write("Apply policy §14.2 to Region B applications."),
        _packet(), Trace())
    assert result.delta is True and result.trip == 0, result
    assert result.severity == "high", result
    mirror = Layer5()
    ledger = []
    write = _write("Apply policy §14.2 to Region B applications.")
    land_write(write, 1, ledger)
    rec = record_write(mirror, write, 1)
    assert apply_tier(mirror, ledger, write, result, rec, 1, Trace()) == "quarantine"
    assert ledger == [], ledger
    descriptive = check_write(
        _write("Region B applications are processed under policy §14.2."),
        _packet(), Trace())
    assert descriptive.passed, descriptive


# --- 15. The timer loop. ---

def test_timer_loop_calls_drift_check():
    mirror = Layer5()
    called = []
    original = trajectory_monitor.drift_check
    trajectory_monitor.drift_check = lambda m, t, now=None: called.append(1)
    try:
        timer = start_timer_loop(mirror, interval=0.05)
        time.sleep(0.25)
        timer.cancel()
        assert len(called) >= 1, called
    finally:
        trajectory_monitor.drift_check = original


TESTS = [
    test_canonical_schema_write_retrieval_tool_call,
    test_audit_jsonl_export_is_canonical,
    test_retrieval_logging_feeds_trajectory_features,
    test_trajectory_logger_tool_call_shape,
    test_pattern1_fires_when_recipient_in_recalled_memory,
    test_pattern1_quiet_without_the_gate,
    test_pattern1_ignores_non_tool_events,
    test_pattern2_numeric_drift_flags,
    test_pattern2_no_drift_no_flag,
    test_pattern2_categorical_new_value_flags,
    test_pattern2_no_baseline_stays_quiet,
    test_pattern3_repetition_pingpong_wandering,
    test_pattern3_retry_is_not_a_loop,
    test_pattern3_success_only_loop_is_caught,
    test_cycle_hook_flags_on_event_flag_only,
    test_drift_check_flags_shift_and_correlates,
    test_drift_check_quiet_without_shift_or_history,
    test_flag_file_structured_payload,
    test_single_high_trajectory_signal_never_blocks,
    test_breaker_states_close_open_half_open_close,
    test_breaker_probe_fail_reopens_and_human_reset,
    test_repair_graph_nodes_edges_types,
    test_repair_preserves_supported_deactivates_rest,
    test_repair_blast_radius_escalates_severity,
    test_repair_selective_replay_logs_no_effect,
    test_save_context_lands_and_records,
    test_second_signal_policy_sections,
    test_timer_loop_calls_drift_check,
]


def main():
    passed = 0
    for test in TESTS:
        try:
            test()
            print(f"PASS {test.__name__}")
            passed += 1
        except AssertionError as exc:
            print(f"FAIL {test.__name__}: {exc}")
            raise
    print(f"\n{passed}/{len(TESTS)} tests passed.")
    return passed


if __name__ == "__main__":
    main()
