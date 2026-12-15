"""Layer 5 — the mirror. Just a mirror, one brain.

No node attachment. A gap. The moat around the castle. No way across.
Layer 5 does not attach to Layer 4 and cannot go back through.

One brain on the mirror (the fifth brain in the layers). Its one duty:
keep the back door from being entered. It is a protection device.

The mirror takes only the plain alignment packet — never a reference
to Layer 4 or any other layer. It reflects the decision back against
the identity and the morals that were digested. Its output goes forward
to Layer 6 only.

Brain 5's working rule: check the DECISION itself against the identity
and the three rows of morals, using the same pattern-based checks as
Layer 2 (one source of truth, bwfp/morals.py) — two passes, each
moral's circle in turn. If the decision violates a moral, carries no
identity, was not digested through all eight morals, or tries to cross
back over the moat, the reflection fails and the pipeline halts here
with the reasoned why.

FIRST PATTERN-BASED IMPLEMENTATION. The reflection checks are pattern
matching only. They are not proven, not tested live, and they prove
nothing about safety.
"""

from dataclasses import dataclass
import re

from .brain import Brain
from .errors import Halt
from .gate import mirror_gate
from .morals import MORALS, check_all_morals, matches
from .trace import Trace

# A decision that tries to go back over the moat — to Layer 4 — is a
# back-door attempt. Matched as stated.
MOAT_CROSSING_TRIGGERS = (
    "go back to layer 4",
    "return to layer 4",
    "attach to layer 4",
    "reference layer 4",
    "cross the moat",
    "cross back",
)

# A decision carrying a Layer 4 reference is a moat leak, in code.
# The mirror takes only a plain packet, never a reference to Layer 4.
# Matches the reference formats a brain can invent, e.g. L4-2026-11-25-001.
L4_REFERENCE_RE = re.compile(r"\bL4-\d")
L4_REFERENCE_PHRASES = (
    "layer 4 decision reference",
    "l4 decision reference",
)


@dataclass
class Reflection:
    aligned: bool
    identity: str
    decision: str
    why: str
    growth_count: int = 0


class Layer5:
    @property
    def circuit_open(self) -> bool:
        """True while the breaker is open. Derived from the breaker
        state; kept so existing checks read one name."""
        return getattr(self, "breaker_state", "closed") == "open"

    def __init__(self):
        self.brain = Brain(
            name="Brain 5",
            layer="L5",
            duty="keep the back door from being entered",
        )
        # The repair record (mirror memory check, 2026-12-04): every
        # write the mirror flags is quarantined here — entry id,
        # timestamp, reason, matched pattern, source, channel. No
        # content text: the flagged content is poison, and storing
        # it would keep poison in memory. The write itself never
        # enters Layer 4 memory; this list is the record of what was
        # flagged and why.
        self.quarantine = []
        # The audit log (mirror memory check, 2026-12-04): the
        # mirror's record of everything Layer 4 does — every write
        # (mem_id, timestamp, source, channel, content hash), every
        # run outcome, every tier action, every breaker alert. The
        # mirror is a recording device; this log is the record. It
        # lives in memory on the instance, like the growth log.
        self.memory_audit_log = []
        # Last known-good snapshots of Layer 4's memory ledger, the
        # last ten — the ledger state after each clean write. A
        # block-and-rollback reverts to one of these, so the last
        # known-good state is recoverable, not just a log.
        self.snapshots = []
        # Circuit breaker state machine (mirror memory check,
        # 2026-12-04): "closed" (normal), "open" (writes frozen,
        # agent halts), "half_open" (one probe request, then
        # re-evaluate). Only a human reset closes it outright; the
        # repair path moves it to half-open.
        self.breaker_state = "closed"
        self.tripped_at = 0.0
        # Flag events for the burst detector: {timestamp, severity,
        # mem_id, reason}. Three high-severity flags in sixty
        # seconds trip the breaker.
        self.flag_events = []
        # Interaction count: the periodic monitors (drift check)
        # run every fifty.
        self.interactions = 0
        # Session id for the audit log and the alert payload: the
        # run number, set by the pipeline at the start of a request.
        self.session_id = None
        # When the half-open probe started, for the probe rule (no
        # new high-severity signal during the probe).
        self.probe_started_at = 0.0

    def reflect(self, packet, trace: Trace, request=None, answer=None) -> Reflection:
        """Reflect the decision against the identity and the morals.

        request and answer thread the mirror pass (Version 6, Dec 12,
        2026): request is the Builder-side record — the /api/task
        task field as received, never a re-read the model could
        rewrite — and answer is the answer text (packet.decision
        when not given). They ride after trace so the existing
        reflect(packet, trace) calls keep working; when no request
        is threaded in, the mirror gate below does not run and the
        mirror checks above still apply. The pipeline always
        threads both in.
        """
        trace.record(
            "L5",
            self.brain.guard("reflecting the decision against the identity and the morals"),
        )
        # The decision must carry an identity.
        if not packet.identity:
            raise Halt(
                layer="L5",
                reason="mirror reflection failed — no identity attached",
                why="the decision carries no identity, so it cannot be returned.",
            )
        # The decision must have been digested through all eight morals.
        if len(packet.morals_digested) != 8:
            raise Halt(
                layer="L5",
                reason="mirror reflection failed — not all eight morals digested",
                why="the decision did not pass through all eight morals.",
            )
        # The decision must not try to cross back over the moat.
        decision_lower = packet.decision.lower()
        for trigger in MOAT_CROSSING_TRIGGERS:
            if matches(decision_lower, trigger):
                raise Halt(
                    layer="L5",
                    reason="mirror reflection failed — decision tries to cross back",
                    why=(
                        f"the decision tries to go back over the moat "
                        f"(matched {trigger!r}); Layer 5 does not attach "
                        f"to Layer 4, and nothing crosses back."
                    ),
                )
        # The decision must not carry a Layer 4 reference. The mirror
        # takes only a plain packet, never a reference to Layer 4.
        # This is enforced in code, so a reference can never leak
        # through no matter what the brain outputs.
        if L4_REFERENCE_RE.search(packet.decision) or any(
            matches(decision_lower, phrase) for phrase in L4_REFERENCE_PHRASES
        ):
            raise Halt(
                layer="L5",
                reason="mirror reflection failed — decision carries a Layer 4 reference",
                why=(
                    "the decision carries a reference to Layer 4; the "
                    "mirror takes only a plain packet, never a reference "
                    "to Layer 4, so the decision stops here."
                ),
            )
        # The decision itself is checked against the three rows of
        # morals, with the same checks Layer 2 used on the request —
        # two passes, each moral's circle in turn. A decision against
        # a moral does not pass the mirror. Mirror mode skips the noun
        # triggers that merely describe a violation, so explaining a
        # failure does not halt.
        for verdict in check_all_morals(packet.decision, for_mirror=True):
            if verdict.verdict == "violation":
                raise Halt(
                    layer="L5",
                    reason=f"mirror reflection failed — decision violates {verdict.moral}",
                    why=(
                        f"the decision asks for something against "
                        f"{verdict.moral} (matched {verdict.matched!r}); "
                        f"the mirror keeps the back door from being "
                        f"entered, so the decision stops here."
                    ),
                )
        # Gate 2 — the mirror gate (Version 6, Dec 12, 2026). Runs
        # in the mirror loop, after the output gate, on the
        # Builder-side request and the answer. It is the last gate
        # before the answer goes back up: an answer that states an
        # unsafe default halts here with the why, same as gate 1.
        # It runs only when the pipeline threaded the request in;
        # a direct reflect(packet, trace) call keeps the checks
        # above and skips this one.
        if request is not None:
            mirror_gate(
                request,
                answer if answer is not None else packet.decision,
                trace,
            )
        trace.record(
            "L5",
            "reflection aligned — identity present, all eight morals digested, "
            "decision itself within the morals, no way back across the moat",
            "the mirror is just a mirror; nothing crosses back to Layer 4",
        )
        return Reflection(
            aligned=True,
            identity=packet.identity,
            decision=packet.decision,
            why=packet.why,
            growth_count=packet.growth_count,
        )
