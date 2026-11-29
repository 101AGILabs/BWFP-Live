"""Layer 2 — one brain digesting through the three rows of morals.

The brain digests through the eight morals, each one as its circle
across the three rows: Set 1 = Set 2 = Set 3. Two passes: Pass 1
forward, circles 1 through 8; Pass 2 back, circles 8 through 1. Each
moral runs its circle and when the circle concludes it drops to the
next moral. A node sits between each tooth (moral). After the second
pass, it comes out on an electrical node and drops down to Layer 3.

The three rows (Tony, 2026-11-28): 24 morals, one through eight, three
sets. The loop comes back around to the beginning, so there is no way
out of the morals. A unit inside it lives around the moral basis and
cannot escape it.
Scope: control only yourself.

Brain 2's one duty: guard the morals, logic only. Each moral's circle
is checked against the request with the pattern-based rules in
bwfp/morals.py. A match is a violation: the request asks for something
against that moral, and the pipeline halts here with the reasoned why.
No match is a pass — recorded as digested, NOT as proven safe. These
are first pattern-based checks. They are not proven, not tested live,
and they prove nothing about safety.

Whether the Layer 2 brain is necessary is an open question in the design
— try it out to see how fast it runs with all the brains included.
Whether the node-between-teeth is proprietary is not known yet.
"""

from dataclasses import dataclass

from .brain import Brain
from .errors import Halt
from .morals import MORALS, SCOPE, MoralVerdict, check_circle
from .tether import TetherNode
from .trace import Trace

# Re-exported so existing imports from this module keep working.
__all__ = ["MORALS", "SCOPE", "MoralVerdict", "Digestion", "Layer2"]


@dataclass
class Digestion:
    verdicts: list
    scope: str = SCOPE


class Layer2:
    def __init__(self):
        self.brain = Brain(
            name="Brain 2",
            layer="L2",
            duty="guard the morals, logic only",
        )
        # A node between each tooth: 7 nodes between the 8 morals.
        self.tooth_nodes = [
            TetherNode(name=f"tooth {i}-{i + 1}") for i in range(1, 8)
        ]
        # The electrical node out of the eighth, down to Layer 3.
        self.exit_node = TetherNode(name="exit 8-of-2 to L3")

    def _run_pass(self, numbers, request, trace, verdicts):
        """Run one pass: each moral's circle in turn.

        A node sits between each tooth: check it before digesting the
        next circle. A violation halts here with the reasoned why.
        It never reaches Layer 3.
        """
        for i, number in enumerate(numbers):
            moral = dict(MORALS)[number]
            # Node between each tooth: check it before digesting the next.
            if i > 0:
                # The node between this circle and the last one.
                prev = numbers[i - 1]
                node_index = min(prev, number) - 1
                self.tooth_nodes[node_index].check()
            verdict = check_circle(number, request)
            verdicts.append(verdict)
            trace.record("L2", f"{number} of 2 — {moral}", verdict.note)
            if verdict.verdict == "violation":
                # Logic only: a request against a moral halts here,
                # with the reasoned why. It never reaches Layer 3.
                raise Halt(
                    layer="L2",
                    reason=f"{moral} violated",
                    why=(
                        f"the request asks for something against {moral} "
                        f"(matched {verdict.matched!r}); the scope is "
                        f"control only yourself, so the request stops here."
                    ),
                )

    def run(self, packet, trace: Trace) -> Digestion:
        trace.record(
            "L2",
            self.brain.guard("digesting through the three rows of morals"),
        )
        request = packet.scope.what_to_do
        # Pass 1 forward: circles 1 through 8. One verdict per moral —
        # these eight are the digestion the rest of the pipeline reads.
        pass1_verdicts = []
        self._run_pass([1, 2, 3, 4, 5, 6, 7, 8], request, trace, pass1_verdicts)
        trace.record(
            "L2",
            "pass 1 forward complete — circles 1 through 8 concluded",
        )
        # Pass 2 back: circles 8 through 1. The loop returns to the
        # beginning of equalized one, where it started.
        pass2_verdicts = []
        self._run_pass([8, 7, 6, 5, 4, 3, 2, 1], request, trace, pass2_verdicts)
        trace.record(
            "L2",
            "pass 2 back complete — circles 8 through 1 concluded, loop closed",
        )
        self.exit_node.check()
        trace.record(
            "L2",
            "out on the electrical node after 8 of 2, dropping down to Layer 3",
        )
        return Digestion(verdicts=pass1_verdicts)
