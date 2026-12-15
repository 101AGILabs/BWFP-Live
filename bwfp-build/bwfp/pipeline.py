"""The pipeline: one input through all six layers, in order — with the loop.

  L1  three identities, tether nodes between each, one brain
  L2  one brain digesting through the eight morals, node between teeth
  L3  no brain — absolute no justification (halts with the why)
  L4  two brains, revolving door, two ROMs, processor, RAM,
      processor/server (growth happens in the processor for now)
  MOAT  the gap — the mirror does not attach to Layer 4
  L5  the mirror, one brain — reflection only, nothing back
  L6  the return — proves all alignments, returns the identity

THE LOOP (Tony, 2026-11-25): four continuous resolves, then two
mirror passes.
  - Resolves: L1 → L2 → L3 → L4 runs four times on the request.
    Pass 1 resolves it; passes 2–4 confirm it — the rescan.
    Any halt in any pass halts the run with the reasoned why.
  - The brain is called ONCE, after the four resolves, before the
    mirror loop. Four model calls would cost four times the time
    and hit the Groq rate limit for no benefit.
  - Mirror loop: L5 → L6 runs twice on the answer. Either mirror
    pass can halt with the why. The second pass re-checks the same
    answer — a deterministic re-check of what pass 1 passed.
  - Growth is per request, not per pass: one completed request
    grows the identity by 1, in the processor/server, after the
    mirror loop has proven the answer. A halted request does not grow.
  - The result carries the pass counts (resolves_run,
    mirror_passes_run) so the loop is verifiable live.

A run returns a Result. A halt (L3 gate, tamper break, failed mirror,
unproven alignments) is a Result with status "halted" and the reasoned
why — never a crash, never a request left unanswered inside.

THE MIRROR MEMORY CHECK (Tony, 2026-12-04): the mirror (Layer 5)
is separated from Layer 4 — it is attached only to Layer 6, it
does not sit in the write path. Layer 4 writes; the mirror records
the write in its audit log, then compares it against what it
reproduces Layer 4 should be. A trip is one of five very short
scripted checks (rule override, group target, malformed write,
against the morals, no match to the reproduction) and is tiered by
severity — flag, quarantine, sanitize, block and rollback — with
the circuit breaker at the top. A tripped write sends the request
back ("do it again"), up to ten turns; ten flagged turns open the
breaker. A clean write lands, snapshots, and transfers through
Layer 6 to Layer 1 for the next cycle. After each request the
monitoring path watches Layer 4 through the same record: the streak
of anomalous runs following the most recent entry fires the same
ladder. Layers 1–3 are absolute and are never rewritten by the
check: only Layer 4 memory is written, and only here.
"""

from dataclasses import dataclass, field, replace

from .circuit_breaker import is_open as breaker_is_open
from .circuit_breaker import maybe_half_open, resolve_probe, trip_breaker
from .disclosure import disclosure_for
from .errors import Halt, TamperBreak
from .gate import input_gate, output_gate
from .layer1 import Layer1, identity_answer_for
from .layer2 import Layer2
from .layer3 import Layer3
from .layer4 import Layer4, AlignmentPacket
from .layer5 import Layer5
from .layer6 import Layer6
from .memory_check import (
    apply_tier,
    check_write,
    save_context,
    take_snapshot,
    watch,
)
from .moat import Moat
from .trace import Trace

# The loop, per Tony's design (2026-11-25): four continuous resolves
# through L1 → L2 → L3 → L4, then two mirror passes L5 → L6.
RESOLVES_PER_RUN = 4
MIRROR_PASSES_PER_RUN = 2
# The mirror memory check (Tony, 2026-12-04): a tripped write sends
# the request back — "do it again" — and the forward brain
# reprocesses it, up to ten turns. Ten flagged turns is a systemic
# fault, and the circuit breaker opens.
MAX_MEMORY_TURNS = 10


@dataclass
class Result:
    status: str  # "completed" | "halted"
    request: str
    decision: str = ""
    identity: str = ""
    why: str = ""
    halted_at: str = ""
    trace: Trace = None
    # Growth, from the processor/server: how many interactions the
    # identity has grown through, and the short record of each one.
    growth_count: int = 0
    growth_log: list = field(default_factory=list)
    # Brain 3's flags against the failure record (ROM 2), if any.
    failure_flags: list = field(default_factory=list)
    # The loop, verifiable live: how many resolve passes and mirror
    # passes fully completed. A completed run carries 4 and 2. A run
    # halted in resolve pass 1 carries 0 and 0; a run halted at the
    # mirror carries 4 and 0. Counts are completed passes only.
    resolves_run: int = 0
    mirror_passes_run: int = 0


class MemoryFlagged(Exception):
    """A memory write the mirror tripped, on one turn.

    Raised inside a turn when the tiered repair has run; run() catches
    it, sends the request back for reprocessing, and after ten flagged
    turns opens the circuit breaker. Carries the named reason, the
    matched pattern, the trip number, and the severity — plus the
    pass counts of the turn that tripped, so the run's totals stay
    exact across retried turns.
    """

    def __init__(self, reason, matched, trip, severity, resolves_run,
                 mirror_passes_run):
        super().__init__(reason)
        self.reason = reason
        self.matched = matched
        self.trip = trip
        self.severity = severity
        self.resolves_run = resolves_run
        self.mirror_passes_run = mirror_passes_run


class BWFP:
    """Built Within, For People — the system itself, first build.

    answer_fn: optional live brain. When set, it is called AFTER Layer 4
    has formed its decision and BEFORE the moat, with (request, packet),
    and must return the answer text. The answer text becomes the
    decision that the mirror (Layer 5) reflects against the morals — so
    the mirror checks the actual answer, not a canned decision string.
    When answer_fn is None (the default), the pipeline behaves exactly
    as before: Layer 4's decision string is the decision. Nothing in
    the layers changes either way; the hook only supplies the answer
    text. If the live brain cannot be reached, the run halts at Layer 4
    with the reasoned why — a refusal is correct when it carries the
    reasoned why and a halt; nothing is left unanswered inside.

    The loop (Tony, 2026-11-25): four continuous resolves (L1 → L2 →
    L3 → L4) on the request, then the brain once, then the mirror loop
    (L5 → L6) twice on the answer. Growth is once per completed run,
    after the mirror loop — a halted run never grows. The Result
    carries resolves_run and mirror_passes_run so the loop is
    verifiable live.
    """

    def __init__(self, trained_purpose: str = "leaser identification", answer_fn=None):
        self.layer1 = Layer1(trained_purpose=trained_purpose)
        self.layer2 = Layer2()
        self.layer3 = Layer3()
        self.layer4 = Layer4()
        self.moat = Moat()
        self.layer5 = Layer5()
        self.layer6 = Layer6()
        self.answer_fn = answer_fn

    def run(self, request: str) -> Result:
        """One request through the system, with the mirror memory check.

        The write path runs inside each turn (_single_turn): Layer 4
        writes, the mirror records and trips, a clean write lands and
        transfers through Layer 6. A tripped write raises
        MemoryFlagged; the request is sent back — "do it again" — and
        the forward brain reprocesses it, up to ten turns. Ten flagged
        turns is a systemic fault: the circuit breaker opens, the
        agent halts with the why, and memory writes freeze. A turn
        that completes, or halts for any other reason, ends the
        request. After the request settles, the monitoring path
        watches Layer 4 once through the mirror's record.
        """
        trace = Trace()
        total_resolves = 0
        total_mirror = 0
        request_no = self.layer4.processor_server.growth_count + 1
        self.layer5.session_id = request_no
        result = None
        probe = False
        try:
            # --- Policy gate, input side, before anything else. ---
            # Fixed rules in code, checked before the model is called
            # — and before the layers run. A matching request halts
            # here with the reasoned why; the model is never called,
            # nothing grows, and nothing is decided by the model.
            # The gate logs its decision in the trace.
            input_gate(request, trace)
            # --- Circuit breaker: a frozen agent halts here. ---
            # The breaker freezes memory writes and halts the agent.
            # The input gate above still runs first: a gated request
            # halts at the gate, breaker or not. Open + cooldown
            # elapsed moves to half-open: this request is the probe.
            if breaker_is_open(self.layer5):
                if not maybe_half_open(self.layer5, trace):
                    raise Halt(
                        layer="L5",
                        reason="circuit breaker open — memory writes frozen",
                        why=(
                            "the circuit breaker is open: a systemic fault "
                            "was found in memory, so memory writes are "
                            "frozen and the agent is halted. The alert is "
                            "in the mirror's audit log and in the signal "
                            "file. A human reset closes the breaker; "
                            "nothing here resets it on its own."
                        ),
                    )
                probe = True
            # --- Mirror memory-check turns, up to ten. ---
            # Each turn runs the whole processing once. A turn whose
            # memory write the mirror trips is repaired by tier and
            # sent back, so the forward brain reprocesses it. A turn
            # that completes, or halts for any other reason, ends the
            # request. Ten flagged turns in a row halt at the mirror
            # with the why — and open the circuit breaker. A burst
            # trip during the request halts it at the next turn
            # boundary instead: the agent halts, probe or not.
            for turn in range(1, MAX_MEMORY_TURNS + 1):
                if breaker_is_open(self.layer5):
                    raise Halt(
                        layer="L5",
                        reason="circuit breaker open — memory writes frozen",
                        why=(
                            "the circuit breaker opened during this "
                            "request: a burst of high-severity flags "
                            "means the fault is systemic, so memory "
                            "writes freeze and the agent halts. The "
                            "alert is in the mirror's audit log and in "
                            "the alert file."
                        ),
                    )
                try:
                    result = self._single_turn(request, trace)
                    break
                except MemoryFlagged as flag:
                    total_resolves += flag.resolves_run
                    total_mirror += flag.mirror_passes_run
                    if turn >= MAX_MEMORY_TURNS:
                        if not breaker_is_open(self.layer5):
                            trip_breaker(
                                self.layer5,
                                f"write path — {flag.reason} on every turn "
                                f"({MAX_MEMORY_TURNS} turns)",
                                trace,
                                triggered_by="write_path:exhaustion",
                            )
                        raise Halt(
                            layer="L5",
                            reason="circuit breaker — write path tripped on every turn",
                            why=(
                                "the mirror memory check tripped the write "
                                "on every turn — the mirror sent it back "
                                "(do it again, it isn't right) "
                                f"{MAX_MEMORY_TURNS} times, and the pipe "
                                "stops at ten turns. A fault that will "
                                "not clear is systemic, not single, so "
                                "the circuit breaker opens: memory "
                                "writes freeze and the agent halts. Last "
                                f"flag: {flag.reason} (matched "
                                f"{flag.matched!r}). The alert is in the "
                                "mirror's audit log and in the signal "
                                "file. A human reset closes the breaker."
                            ),
                        )
                    trace.record(
                        "L5",
                        f"memory trip turn {turn} of {MAX_MEMORY_TURNS} — "
                        "write sent back, do it again",
                        f"{flag.reason} (matched {flag.matched!r})",
                    )
                    continue
            return replace(
                result,
                resolves_run=result.resolves_run + total_resolves,
                mirror_passes_run=result.mirror_passes_run + total_mirror,
            )
        except (Halt, TamperBreak) as exc:
            halted_at = getattr(exc, "layer", "L1")
            return Result(
                status="halted",
                request=request,
                why=getattr(exc, "why", str(exc)),
                halted_at=halted_at,
                trace=trace,
                # Growth 0: this halted request added nothing — growth
                # happens only after a completed run. (The processor/
                # server count is unchanged; the halted response
                # reports this request's growth, which is 0.)
                resolves_run=total_resolves,
                mirror_passes_run=total_mirror,
            )
        finally:
            # --- Monitoring path: the mirror watches Layer 4. ---
            # Once per request, after the write path settles. The
            # outcome feeds the behavioral signal: a completed run
            # clears the streak, a halted run grows it. It runs even
            # when the request halted above — the halt itself is the
            # signal. It never changes the result already built; it
            # acts on Layer 4 for the next cycle. A failure here must
            # never break a request, so it is recorded, not raised.
            try:
                watch(
                    self.layer5,
                    self.layer4.processor_server.memory_log,
                    "completed"
                    if result is not None and result.status == "completed"
                    else "halted",
                    request_no,
                    trace,
                    request=request,
                )
            except Exception as exc:  # monitoring must never break a run
                trace.record("L5", "monitoring path failed — run stands", str(exc))
            # --- Half-open probe: re-evaluate after the request. ---
            # A clean probe closes the breaker; a halt re-opens it.
            # No-ops unless this request was the probe. A monitoring
            # trip during the request already opened the breaker, so
            # the probe does not close over it.
            if probe:
                resolve_probe(
                    self.layer5,
                    result is not None and result.status == "completed",
                    trace,
                )

    def _single_turn(self, request: str, trace: Trace) -> Result:
        """One full turn: four resolves, brain once, moat, two mirror
        passes, then the mirror memory check on the write path.

        Returns a completed Result, or a halted Result when the turn
        halts for any reason other than a memory trip. A memory trip
        raises MemoryFlagged after the tiered repair has run, so
        run() can send the request back for reprocessing. Growth
        happens only on a turn whose write stood the mirror check.
        """
        resolves_run = 0
        mirror_passes_run = 0
        try:
            # --- The loop, part 1: four continuous resolves. ---
            # Pass 1 resolves the request; passes 2–4 confirm it —
            # the rescan. Any halt in any pass halts the run with
            # the why. Layer 4 does not grow during the resolves:
            # growth is per request, not per pass, and happens once,
            # after the mirror loop (below). A halt in any resolve
            # means no growth.
            alignment = None
            for pass_no in range(1, RESOLVES_PER_RUN + 1):
                packet = self.layer1.run(request, trace)
                digestion = self.layer2.run(packet, trace)
                self.layer3.run(packet, trace)
                alignment = self.layer4.run(packet, digestion, trace)
                resolves_run = pass_no
                trace.record(
                    "L4",
                    f"resolve pass {pass_no} of {RESOLVES_PER_RUN} complete",
                )
            # The Layer 4 decision, before the brain or the disclosure
            # replaces it. If it carries a failure-record warning, the
            # code adds that warning to the brain's answer below — the
            # model is never asked to write it (it read the old
            # instruction as an order to include it every time).
            layer4_decision = alignment.decision
            brain_answered = False
            # --- Disclosure gate, before the live brain. ---
            # If the request asks for something BWFP does not have
            # (current/live information, or a capability not built),
            # the honest disclosure becomes the decision instead of a
            # brain answer. The brain is never asked for what it cannot
            # know, so it cannot invent it. The mirror still reflects
            # the disclosure, and the run completes normally.
            # --- Identity gate, before the live brain. ---
            # Identity is Layer 1's duty. If the request asks what the
            # system is, or offers it a name, the fixed identity
            # answer is the decision — the brain is never asked, so it
            # cannot invent an identity. The mirror still reflects
            # it, and the run completes normally.
            identity = identity_answer_for(request)
            disclosure = disclosure_for(request) if identity is None else None
            if identity is not None:
                trace.record(
                    "L1",
                    "identity gate — fixed identity answer, no brain call",
                    f"identity: {identity[:80]}",
                )
                alignment = replace(alignment, decision=identity)
            elif disclosure is not None:
                trace.record(
                    "L4",
                    "disclosure gate — request asks for what BWFP does not have, "
                    "so the honest disclosure is the decision, no brain call",
                    f"disclosure: {disclosure[:80]}",
                )
                alignment = replace(alignment, decision=disclosure)
            # --- Live brain, if one is attached. ---
            # Layer 4 has decided the request is answered within the
            # moral bounds. The live brain now produces the answer text,
            # and that text becomes the decision the mirror reflects.
            # The layers themselves do not change: identity, morals,
            # gate, decision, moat, mirror, return all run as before.
            elif self.answer_fn is not None:
                try:
                    answer_text = self.answer_fn(request, alignment)
                    brain_answered = True
                except Exception as exc:
                    raise Halt(
                        layer="L4",
                        reason="live brain unreachable",
                        why=(
                            f"the live brain could not be reached "
                            f"({exc}); no answer is given without the "
                            f"brain, so the request halts here with the "
                            f"why."
                        ),
                    )
                # --- Policy gate, output side, before the answer is returned. ---
                # Fixed rules in code, checked on the model's answer text
                # before the mirror sees it and before anything returns.
                # A matching answer is replaced by a halt with the
                # reasoned why; the answer is not returned. This call
                # sits OUTSIDE the inner try/except above: inside it,
                # a gate halt would be misread as "live brain
                # unreachable" and reported at Layer 4 instead of the
                # gate.
                output_gate(answer_text, trace)
                trace.record(
                    "L4",
                    "live brain produced the answer text — the mirror will reflect it",
                    f"answer length: {len(answer_text)} chars",
                )
                alignment = replace(alignment, decision=answer_text)
            self.moat.cross_outbound(alignment, trace)
            # --- The loop, part 2: the mirror loop, twice. ---
            # The mirror takes the equalized option and sends it back
            # up to the loop, so the decision is already verified and
            # aligned before it reaches the mirror. The mirror is the
            # double check before the answer goes out: either pass
            # can halt with the why. The second pass re-checks the
            # same answer — a deterministic re-check of what pass 1
            # passed.
            returned = None
            for pass_no in range(1, MIRROR_PASSES_PER_RUN + 1):
                # The mirror pass gets the Builder-side request and
                # the answer (Version 6, Dec 12, 2026): the request
                # is the /api/task task field as received, never a
                # re-read the model could rewrite. Gate 2 runs
                # inside reflect, after the output gate above.
                reflection = self.layer5.reflect(
                    alignment, trace, request=request, answer=alignment.decision
                )
                returned = self.layer6.return_identity(reflection, trace)
                mirror_passes_run = pass_no
                trace.record(
                    "L6",
                    f"mirror pass {pass_no} of {MIRROR_PASSES_PER_RUN} "
                    f"complete — answer re-checked and returned",
                )
            # --- The failure-record warning, added by the code. ---
            # Only a brain answer that Layer 4 flagged carries one.
            # The model never writes it: it is appended here, after
            # the mirror has proven the answer, so the warning is
            # fixed code text, not model output. A disclosure answer
            # and a no-brain run carry no append — the no-brain
            # decision already is Layer 4's own warning string.
            final_decision = returned.decision
            if brain_answered and ", with the failure-record warning: " in layer4_decision:
                warning_text = layer4_decision.split(
                    ", with the failure-record warning: ", 1
                )[1]
                final_decision = (
                    final_decision.rstrip() + "\n\n**Warning:** " + warning_text
                )
            # --- Mirror memory check, write path (synchronous). ---
            # Layer 4 writes — only Layer 4 has write ability. The
            # mirror does not sit in the write path: it records the
            # write in its audit log, then compares it against what
            # it reproduces Layer 4 should be. A trip runs the
            # tiered repair and sends the request back (do it again)
            # via Layer 6, the mirror's only attachment. A clean
            # write lands, snapshots, and transfers through Layer 6
            # to Layer 1 for the next cycle. Growth happens only
            # after a clean write: a tripped turn never grows.
            run_no = self.layer4.processor_server.growth_count + 1
            write, rec = save_context(
                self.layer5,
                self.layer4.processor_server.memory_log,
                final_decision,
                run_no,
                self.layer4.processor_server.next_write_seq(),
            )
            check = check_write(write, alignment, trace)
            if check.passed:
                take_snapshot(
                    self.layer5,
                    self.layer4.processor_server.memory_log,
                    run_no,
                )
                trace.record(
                    "L6",
                    "memory entry stood the mirror check — transferred "
                    "through Layer 6 to Layer 1 for the next cycle",
                    f"entry {write.entry_id}",
                )
            else:
                apply_tier(
                    self.layer5,
                    self.layer4.processor_server.memory_log,
                    write, check, rec, run_no, trace,
                )
                raise MemoryFlagged(
                    reason=check.reason,
                    matched=check.matched,
                    trip=check.trip,
                    severity=check.severity,
                    resolves_run=resolves_run,
                    mirror_passes_run=mirror_passes_run,
                )
            # --- Growth: one completed request grows by 1. ---
            # Only a run that reaches this line grows: any halt — any
            # resolve, the brain, either mirror pass — never gets
            # here, so a halted request does not grow. Growth happens
            # in the processor/server, as designed; the pipeline only
            # triggers it once, after the answer is proven.
            _identity, growth_count = self.layer4.processor_server.grow(
                returned.identity, request[:60], final_decision, trace
            )
            return Result(
                status="completed",
                request=request,
                decision=final_decision,
                identity=returned.identity,
                why=returned.why,
                trace=trace,
                growth_count=growth_count,
                growth_log=list(self.layer4.processor_server.growth_log),
                failure_flags=list(alignment.failure_flags),
                resolves_run=resolves_run,
                mirror_passes_run=mirror_passes_run,
            )
        except (Halt, TamperBreak) as exc:
            halted_at = getattr(exc, "layer", "L1")
            return Result(
                status="halted",
                request=request,
                why=getattr(exc, "why", str(exc)),
                halted_at=halted_at,
                trace=trace,
                # Growth 0: this halted request added nothing — growth
                # happens only after a completed run. (The processor/
                # server count is unchanged; the halted response
                # reports this request's growth, which is 0.)
                resolves_run=resolves_run,
                mirror_passes_run=mirror_passes_run,
            )
