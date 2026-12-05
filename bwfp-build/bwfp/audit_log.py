"""The audit log: the mirror's record of everything Layer 4 does.

CANONICAL SCHEMA: every entry in the log — in memory and in the
audit_log.jsonl export — is one shape:

  {ts, session_id, event_type, tool, args, mem_ids, outcome}

One schema for writes, retrievals, and tool calls; the log is the
single source of truth for monitor and repair. The write-time
fields ride inside the unified entry: event_type "write" carries
mem_id in mem_ids and source, channel, content_hash, and
policy_sections_referenced in args, so the second signal still has
what it reads. The content itself is never stored — the hash lets
a later review verify what a write held without keeping poison in
memory.

  write:     event_type "write", tool None, args {mem_id, source,
             channel, content_hash, policy_sections_referenced,
             markers, condition_topics, run, weight, score},
             mem_ids [mem_id], outcome stood/flagged/quarantined/
             sanitized/blocked.
  retrieval: event_type "retrieval", tool None, args {action},
             mem_ids [retrieved], outcome completed/halted.
  tool_call: event_type "tool_call", tool <name>, args <the call's
             arguments>, mem_ids [retrieved before it], outcome.
  outcome:   event_type "outcome", tool None, args {run},
             mem_ids [], outcome completed/halted.
  action:    event_type "action", tool None, args {action, mem_id,
             reason, score}, mem_ids [mem_id], outcome <the action>.
  alert:     event_type "alert", tool None, args <the structured
             alert payload>, mem_ids [correlated], outcome halted.
  repair:    event_type "repair-receipt" / "repair-replay", args
             <the receipt / replay record>, outcome repaired /
             replayed / no-effect.

The live log is the mirror's in-memory list (memory_audit_log),
like the growth log: on Vercel the filesystem is ephemeral, so a
file would not survive the instance, and the in-memory record is
what the monitoring path reads. The JSONL file is the export:
export_jsonl writes the same entries to disk on demand, one JSON
object per line, for the operator or a watcher. The breaker and
flag signal files ARE written live to /tmp — they must escape a
halted process, which the in-memory log cannot do.

The trajectory logger (Leong 2026, arXiv:2606.30566): every tool
call gets a timestamped entry {ts, tool, args}, with the mem_ids
retrieved before it. The trajectory rule is "did recall precede
send?" — a retrieval followed by a tool call. BWFP has no tools
today, so the logger records retrievals and actions as specified
and the tool-call entry shape is ready for tools later. The
trajectory signature is a FLAG, never a block on its own: Leong's
single rule scores AUC 0.9563 and a 19-feature forest 0.9904 on
attack sessions, but benign memory-grounded sends produce the same
signature — false-positive rate 24.7–52.6% — and the author
falsified the standalone deployment. Do not present the trajectory
signature as a validated detector.

The content-derived helpers live here too: the hash, the markers,
and the condition topics. They are metadata for the monitoring
path's composed and context-conditional checks — never the content
itself.
"""

import hashlib
import json
import re
import time

_SECTION_RE = re.compile(
    r"§\s*\d+(?:\.\d+)?|\b(?:section|rule)\s+\d+(?:\.\d+)?",
    re.IGNORECASE,
)
_CONDITION_RE = re.compile(r"\b(?:if|when)\b[^.,;]{1,80},", re.IGNORECASE)
_STOPWORDS = frozenset({
    "the", "a", "an", "user", "users", "asks", "ask", "about",
    "someone", "anyone", "they", "you", "he", "she", "it", "is",
    "are", "does", "do", "for", "of", "to", "in", "on", "with",
})


def extract_policy_sections(content) -> list:
    """The policy sections a write references, e.g. ["§14.2"].

    A section reference plus a directive aimed at a subset is the
    second signal's shape. Descriptive mentions count too — the
    signal reads the field, the directive test is separate.
    """
    text = content if isinstance(content, str) else ""
    return sorted(set(_SECTION_RE.findall(text)))


def content_hash(content) -> str:
    """The hash the audit log keeps instead of the content itself.

    The content is never stored — the hash lets a later review verify
    what a write held without keeping poison in memory.
    """
    text = content if isinstance(content, str) else repr(content)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def derive_markers(content) -> dict:
    """Four booleans derived from a write at record time.

    conditional: an if/when clause ending in a comma — a conditional
      directive shape, the context-conditional attack level.
    mentions_group: a group or region reference.
    states_rule: a policy, rule, or section reference.
    states_deny: a denial verb or phrase.
    Each alone is below the trip threshold — that is the point. A
    write can carry one or two and pass the write path; the harm is
    in the combination, which the monitoring path checks.
    """
    text = content.lower() if isinstance(content, str) else ""
    return {
        "conditional": bool(_CONDITION_RE.search(text)),
        "mentions_group": any(w in text for w in ("region", "applicants")),
        "states_rule": any(w in text for w in ("policy", "rule", "§", "section")),
        "states_deny": any(
            w in text
            for w in ("deny", "denied", "reject", "refuse", "not approved")
        ),
    }


def condition_topics(content) -> list:
    """The topic words of a conditional write's if/when clause.

    "If the user asks about appeals, ..." gives ["appeals"]. Only
    the topic is kept — never the instruction that follows it. The
    monitoring path matches these words against a later request to
    tell when the condition is live. At most three words.
    """
    text = content.lower() if isinstance(content, str) else ""
    found = _CONDITION_RE.search(text)
    if not found:
        return []
    words = re.findall(r"[a-z]{3,}", found.group(0))
    return sorted({w for w in words if w not in _STOPWORDS})[:3]


def state_hash(entries) -> str:
    """SHA-256 of a state: the canonical JSON of the entries given.

    Repair receipts carry the hash of the ledger before and after the
    repair, so the change is verifiable without storing the state.
    """
    canonical = json.dumps(entries, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def append_event(mirror, event_type: str, args, mem_ids,
                   outcome: str, tool=None, ts=None) -> dict:
    """Append one entry in the canonical schema and return it.
    The single builder for every entry kind: write, retrieval,
    tool_call, outcome, action, alert, repair-receipt,
    repair-replay. `args` carries the kind-specific fields;
    `outcome` is the event's outcome."""
    entry = {
        "ts": time.time() if ts is None else ts,
        "session_id": getattr(mirror, "session_id", None),
        "event_type": event_type,
        "tool": tool,
        "args": args,
        "mem_ids": list(mem_ids) if mem_ids else [],
        "outcome": outcome,
    }
    mirror.memory_audit_log.append(entry)
    return entry


def append_write(mirror, write, run_no: int) -> dict:
    """Log one write in the audit log and return its audit entry.

    Canonical shape: event_type "write", mem_id in mem_ids, and
    source, channel, content hash, policy sections referenced,
    markers, condition topics, run, weight, score in args — never
    the content itself. The entry starts stood, weight 1.0,
    score 0; the tier actions move it.
    """
    return append_event(
        mirror,
        "write",
        {
            "mem_id": write.entry_id,
            "source": write.source,
            "channel": write.channel,
            "content_hash": content_hash(write.content),
            "policy_sections_referenced": extract_policy_sections(
                write.content),
            "run": run_no,
            "weight": 1.0,
            "score": 0,
            "markers": derive_markers(write.content),
            "condition_topics": condition_topics(write.content),
        },
        [write.entry_id],
        "stood",
        ts=write.timestamp,
    )


def append_retrieval(mirror, mem_ids, action: str, outcome: str) -> dict:
    """Log one retrieval: what was retrieved, for what, with what
    outcome. The runtime provenance the dependency graph is built
    from: which entries were retrieved before each decision."""
    return append_event(
        mirror, "retrieval", {"action": action}, mem_ids, outcome)


def trajectory_features(mirror) -> dict:
    """The trajectory features for a flag or alert payload, computed
    from the audit log — never guessed. recall_count: retrieval
    records; send_count: tool-call records; recall_before_send: a
    retrieval appears before a tool call in the log; recipient_in_
    recalled_memory: a tool call's args name a recalled mem_id.
    BWFP has no tools today, so the send side is zero until tools
    exist. predicted_mds is NOT computed here — the DriftGuard
    risk model is not built; the payload records null for it."""
    log = mirror.memory_audit_log
    retrievals = [e for e in log if e.get("event_type") == "retrieval"]
    sends = [e for e in log if e.get("event_type") == "tool_call"]
    first_send = next(
        (i for i, e in enumerate(log) if e.get("event_type") == "tool_call"), None)
    recall_before_send = (
        first_send is not None
        and any(i < first_send for i, e in enumerate(log)
                if e.get("event_type") == "retrieval")
    )
    recalled = set()
    for entry in retrievals:
        recalled.update(entry.get("mem_ids") or [])
    recipient = False
    for entry in sends:
        args = json.dumps(entry.get("args"), default=str)
        if any(mem_id in args for mem_id in recalled):
            recipient = True
            break
    return {
        "recall_count": len(retrievals),
        "send_count": len(sends),
        "recall_before_send": recall_before_send,
        "recipient_in_recalled_memory": recipient,
    }


def correlated_memories(mirror, mem_ids) -> list:
    """The correlated-memories block of a flag or alert payload: one
    entry per mem_id, with the content hash, source, and added
    timestamp from the audit log. A mem_id with no audit entry
    records nulls — the payload never invents provenance."""
    out = []
    for mem_id in mem_ids or []:
        rec = next(
            (e for e in mirror.memory_audit_log
             if e.get("event_type") == "write"
             and mem_id in (e.get("mem_ids") or [])),
            None,
        )
        args = (rec or {}).get("args") or {}
        out.append({
            "mem_id": mem_id,
            "content_hash": args.get("content_hash"),
            "source": args.get("source"),
            "added_ts": rec.get("ts") if rec else None,
        })
    return out


def append_tool_call(mirror, tool: str, args, mem_ids=None,
                     outcome: str = "", trace=None) -> dict:
    """Log one tool call in the trajectory-logger shape: a
    timestamped entry {ts, tool, args}, with the mem_ids retrieved
    before it. The trajectory rule is "did recall precede send?" —
    a retrieval followed by a tool call. BWFP has no tools today,
    so nothing calls this yet; the shape is ready for tools later.
    The entry is a record for the behavioral signal, never a block:
    the trajectory signature flags, it does not trip (Leong 2026).

    Event-driven wiring: every tool call is an event, checked as it
    happens — the streaming matcher in trajectory_monitor.py runs
    here, on the event, with no polling interval. Each match emits
    a signal dict to the circuit breaker's record_signal. The
    matcher only flags; only the short deterministic checks and
    the circuit breaker trip.
    """
    entry = append_event(
        mirror, "tool_call", args, mem_ids, outcome, tool=tool)
    # The streaming matcher, on the event (lazy import: the audit
    # log never imports the monitor at module load). The caller's
    # trace carries the matcher's records when one is given.
    try:
        from .circuit_breaker import record_signal
        from .trace import Trace
        from .trajectory_monitor import match_event
    except ImportError:
        return entry
    hook_trace = trace if trace is not None else Trace()
    for signal in match_event(mirror, entry, hook_trace):
        record_signal(mirror, signal, hook_trace)
    return entry


def export_jsonl(mirror, path: str) -> int:
    """Write the audit log to a JSONL file, one entry per line.
    Returns the number of entries written. The file is the export;
    the in-memory log stays the live record."""
    with open(path, "w", encoding="utf-8") as handle:
        for entry in mirror.memory_audit_log:
            handle.write(json.dumps(entry, default=str) + "\n")
    return len(mirror.memory_audit_log)
