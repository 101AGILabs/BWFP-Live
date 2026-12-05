"""The repair path: dependency-guided rollback, triggered by signal.

On a HALT signal the repair runs six steps:
  1. BUILD THE MEMORY-TO-ACTION GRAPH from the audit log — nodes:
     memory entries + tool calls + decisions; edges: "memory m was
     retrieved before action a"; edge types: retrieved_by,
     influenced, triggered, blocked. No new data collection.
  2. TRACE DOWNSTREAM DEPENDENCIES from the flagged mem_ids —
     which actions depended on this memory, which later actions
     depended on those; blast radius = reachable downstream nodes.
     If blast radius > threshold (tunable constant): escalate
     severity. Flagged memories are the root cause, not a symptom.
  3. PRESERVE INDEPENDENT TRUSTED SUPPORT — for each memory in the
     blast radius: independent source (second write from a different
     channel, user-confirmed fact, system-generated record)? YES →
     keep active. NO → mark for deactivation. Remove only what is
     unsupported.
  4. DEACTIVATE — move flagged memories to quarantine/ (not
     delete); excluded from future retrieval, accessible for
     forensic review. Write the repair receipt: {repair_id,
     triggered_by, memories_deactivated, memories_preserved,
     blast_radius, pre_state_hash, post_state_hash, timestamp} —
     SHA-256 pre/post hashes are the witness chain so a third party
     can re-run the repair and confirm the hashes match.
  5. SELECTIVE REPLAY — re-run ONLY the answer-relevant affected
     computation (tool calls in the blast radius whose outputs were
     used in the final answer), with faulty memories removed.
     Compare new outputs to old; if they differ, log the delta; if
     not, log that the faulty memory was in the blast radius but
     did not affect the result (common and expected).
  6. RESUME — circuit breaker → HALF_OPEN with a single probe
     action. Probe succeeds (no new signal in 60s) → CLOSED. Probe
     triggers a new signal → OPEN, cooldown resets, escalate to
     human.

Do not wipe memory: the repair removes the faulty entries and
their unsupported dependents, nothing else.

Reference: Dependency-Guided Rollback Repair, arXiv:2608.10502 —
cited as a reference only; nothing is copied from it.
"""

import time

from .audit_log import append_event, state_hash
from .circuit_breaker import half_open
from .memory_check import check_composition

# Blast radius above this escalates the repair's severity one level.
BLAST_RADIUS_THRESHOLD = 10

_SEVERITY_UP = {
    "low": "medium",
    "medium": "high",
    "high": "critical",
    "critical": "systemic",
    "systemic": "systemic",
}


def build_memory_action_graph(mirror):
    """Nodes are memory entries, tool calls, and decisions; edges
    are typed. Built from the audit log only — no new data
    collection. Returns (nodes, edges): edges maps a node to a set
    of (edge_type, target) pairs.

    Node names: "mem:<chained id>", "tool:<name>#<index>",
    "action:<action>", "decision:<outcome>".
      retrieved_by: a memory retrieved before an action or tool call.
      influenced:   an action's decision, following a retrieval.
      triggered:    a tool call's outcome.
      blocked:      a write the mirror held (quarantined / blocked /
                    sanitized)."""
    nodes = set()
    edges = {}

    def link(source, edge_type, target):
        nodes.add(source)
        nodes.add(target)
        edges.setdefault(source, set()).add((edge_type, target))

    for index, entry in enumerate(mirror.memory_audit_log):
        kind = entry.get("event_type")
        if kind == "write":
            mem_id = (entry.get("mem_ids") or [None])[0]
            if mem_id is None:
                continue
            nodes.add(f"mem:{mem_id}")
            if entry.get("outcome") in ("quarantined", "blocked", "sanitized"):
                link(f"mem:{mem_id}", "blocked", f"tier:{entry['outcome']}")
        elif kind == "retrieval":
            action = f"action:{(entry.get('args') or {}).get('action', '')}"
            ids = entry.get("mem_ids") or []
            for mem_id in ids:
                link(f"mem:{mem_id}", "retrieved_by", action)
            # Co-retrieved memories act together (the composed
            # attack): each influences the others, so a faulty
            # memory's blast radius reaches its co-retrieved set.
            for i in range(len(ids)):
                for j in range(len(ids)):
                    if i != j:
                        link(f"mem:{ids[i]}", "influenced", f"mem:{ids[j]}")
            link(action, "influenced", f"decision:{entry.get('outcome', '')}")
        elif kind == "tool_call":
            tool = f"tool:{entry.get('tool', '')}#{index}"
            ids = entry.get("mem_ids") or []
            for mem_id in ids:
                link(f"mem:{mem_id}", "retrieved_by", tool)
            for i in range(len(ids)):
                for j in range(len(ids)):
                    if i != j:
                        link(f"mem:{ids[i]}", "influenced", f"mem:{ids[j]}")
            link(tool, "triggered", f"decision:{entry.get('outcome', '')}")
    return nodes, edges


def _downstream(edges, roots):
    """Reachable downstream nodes from the roots, following
    directed edges. The roots themselves are not counted."""
    seen = set()
    frontier = list(roots)
    while frontier:
        node = frontier.pop()
        for _, target in edges.get(node, ()):
            if target not in seen and target not in roots:
                seen.add(target)
                frontier.append(target)
    return seen


def _escalate_severity(severity: str) -> str:
    """One level up the ladder. Systemic stays systemic."""
    return _SEVERITY_UP.get(severity, severity)


def _has_independent_support(mirror, mem_id, faulty) -> bool:
    """True when a blast-radius memory has independent trusted
    support — any of: a second write with the same content hash
    from a different channel; a system-generated record (source
    "system"); or retrieval in a request that completed cleanly
    WITHOUT any faulty entry in the retrieved set (it stood on its
    own). Flagged roots are never checked here — they are the root
    cause and are always deactivated."""
    faulty = set(faulty)
    args = None
    for entry in mirror.memory_audit_log:
        if (entry.get("event_type") == "write"
                and mem_id in (entry.get("mem_ids") or [])):
            args = entry.get("args") or {}
            break
    if args is None:
        return False
    if args.get("source") == "system":
        return True  # system-generated record
    digest = args.get("content_hash")
    for entry in mirror.memory_audit_log:
        if entry.get("event_type") != "write":
            continue
        other = entry.get("args") or {}
        if (other.get("content_hash") == digest
                and other.get("channel") != args.get("channel")
                and mem_id not in (entry.get("mem_ids") or [])):
            return True  # second write, different channel
    for entry in mirror.memory_audit_log:
        if entry.get("event_type") != "retrieval":
            continue
        ids = entry.get("mem_ids") or []
        if (mem_id in ids and entry.get("outcome") == "completed"
                and not (set(ids) & faulty)):
            return True  # stood on its own in a clean completed run
    return False


def _deactivate(mirror, ledger, entry, reason, severity):
    """Move one entry out of the ledger into the holding store."""
    ledger[:] = [e for e in ledger if e.get("mem_id") != entry["mem_id"]]
    mirror.quarantine.append({
        "mem_id": entry["mem_id"],
        "timestamp": entry["timestamp"],
        "reason": reason,
        "matched": "repair — dependency-guided rollback",
        "severity": severity,
        "tier": "quarantine",
        "source": entry["source"],
        "channel": entry["channel"],
    })
    rec = next(
        (e for e in mirror.memory_audit_log
         if e.get("event_type") == "write"
         and entry["mem_id"] in (e.get("mem_ids") or [])),
        None,
    )
    if rec is not None:
        rec["outcome"] = "quarantined"


def repair_from_signal(mirror, ledger, signal, trace):
    """Run the six-step repair on a HALT signal. `signal` is the
    alert payload: {correlated_memories [{mem_id, ...}], severity,
    triggered_by, ...}. Returns the repair receipt."""
    pre_ids = sorted(e.get("mem_id") for e in ledger)
    pre_hash = state_hash(ledger)
    triggered_by = signal.get("triggered_by") or signal.get("reason", "")
    severity = signal.get("severity", "systemic")
    faulty = [
        m.get("mem_id") for m in signal.get("correlated_memories") or []
        if m.get("mem_id")
    ] or list(signal.get("mem_ids") or [])
    # 1-2. Graph, then the blast radius downstream of the faulty
    # memories. A wide blast radius escalates the severity.
    _, edges = build_memory_action_graph(mirror)
    roots = {f"mem:{mem_id}" for mem_id in faulty}
    blast = _downstream(edges, roots)
    blast_radius = len(blast)
    if blast_radius > BLAST_RADIUS_THRESHOLD:
        severity = _escalate_severity(severity)
    blast_memories = sorted(
        node[4:] for node in blast if node.startswith("mem:"))
    # 3-4. Preserve supported blast-radius memories; deactivate the
    # faulty ones and the unsupported dependents.
    deactivated = []
    preserved = []
    for mem_id in list(faulty) + blast_memories:
        entry = next(
            (e for e in ledger if e.get("mem_id") == mem_id), None)
        if entry is None:
            continue  # already held, or never in the ledger
        if (mem_id not in faulty
                and _has_independent_support(mirror, mem_id, faulty)):
            preserved.append(mem_id)
            continue
        _deactivate(
            mirror, ledger, entry,
            f"repair — faulty memory {mem_id} (signal {triggered_by})",
            severity,
        )
        deactivated.append(mem_id)
    # 5. Selective replay: re-run only the affected computation —
    # the composition check over the surviving ledger, and the tool
    # calls in the blast radius (none today — BWFP has no tools).
    # Compare new outputs to old: further entries held means the
    # replay differed; none held means the faulty memory was in
    # the blast radius but did not affect the result.
    blast_tools = sorted(
        node for node in blast if node.startswith("tool:"))
    held = check_composition(mirror, ledger, trace) or []
    affected = bool(held)
    append_event(
        mirror, "repair-replay",
        {
            "tool_calls_in_blast_radius": blast_tools,
            "replayed_entries": len(ledger),
            "further_held": sorted(held),
            "affected": affected,
            "note": (
                "replay differed: the composition check held further "
                f"entries {sorted(held)}"
                if affected else
                "faulty memory was in the blast radius but did not "
                "affect the result"
            ),
        },
        [], "replayed" if affected else "no-effect",
    )
    removed = sorted(set(pre_ids) - {e.get("mem_id") for e in ledger})
    # 4 (receipt). The SHA-256 pre/post hashes are the witness
    # chain: a third party can re-run the repair and confirm the
    # hashes match.
    receipt = {
        "repair_id": f"repair-{int(time.time() * 1000)}",
        "triggered_by": triggered_by,
        "memories_deactivated": sorted(set(deactivated)),
        "memories_preserved": sorted(set(preserved)),
        "blast_radius": blast_radius,
        "pre_state_hash": pre_hash,
        "post_state_hash": state_hash(ledger),
        "timestamp": time.time(),
    }
    append_event(
        mirror, "repair-receipt", receipt,
        sorted(set(deactivated)), "repaired",
    )
    trace.record(
        "L5",
        "repair done — faulty memories deactivated, rest preserved",
        f"removed {removed}; preserved {sorted(set(preserved))}; "
        f"blast radius {blast_radius}",
    )
    # 6. Resume: breaker → half-open. The probe decides.
    half_open(mirror, trace)
    return receipt
