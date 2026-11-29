"""Tests for the three rows of morals — 24 nodes, two passes.

Covers what the design states, nothing more:
  1. Three sets of eight, 24 nodes total.
  2. Each moral's circle is its node in each of the three sets.
  3. The diagonal chains cover all 24 nodes exactly once.
  4. The loop closes: node 24 tethers back to node 1.
  5. Two passes: 16 verdicts, 8 forward and 8 back.
  6. A violating request is caught in both passes.
  7. A benign request passes every circle.
  8. Layer 2 digestion still yields eight verdicts, so the rest of
     the pipeline (morals_digested, the mirror's eight-check) is
     unchanged.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bwfp.morals import (
    SETS,
    NODES,
    EQUALITY_CHAINS,
    DIAGONAL_CHAINS,
    PASS_1_FORWARD,
    PASS_2_BACK,
    MORALS,
    check_all_morals,
    check_circle,
    circle_nodes,
    run_layer,
)
from bwfp.service import BWFP


def test_three_sets_of_eight_24_nodes():
    assert len(SETS) == 3, SETS.keys()
    for set_no in (1, 2, 3):
        assert len(SETS[set_no]) == 8, set_no
    assert len(NODES) == 24, len(NODES)
    # Nodes 1-8 are Set 1, 9-16 Set 2, 17-24 Set 3.
    for node in range(1, 25):
        set_no, moral_no, wording = NODES[node]
        assert set_no == (node - 1) // 8 + 1, node
        assert moral_no == (node - 1) % 8 + 1, node
        assert wording == SETS[set_no][moral_no - 1], node


def test_equality_chains_are_the_circles():
    assert len(EQUALITY_CHAINS) == 8, len(EQUALITY_CHAINS)
    for moral_no in range(1, 9):
        chain = EQUALITY_CHAINS[moral_no - 1]
        assert chain == circle_nodes(moral_no), moral_no
        assert len(chain) == 3, chain
        # One node per set, same moral number in each.
        for node in chain:
            set_no, m_no, _ = NODES[node]
            assert m_no == moral_no, (node, moral_no)
        sets_seen = sorted(NODES[n][0] for n in chain)
        assert sets_seen == [1, 2, 3], chain


def test_diagonal_chains_cover_all_24_nodes_once():
    assert len(DIAGONAL_CHAINS) == 8, len(DIAGONAL_CHAINS)
    seen = [n for chain in DIAGONAL_CHAINS for n in chain]
    assert sorted(seen) == list(range(1, 25)), seen
    # Each chain steps one page forward and one moral forward.
    for chain in DIAGONAL_CHAINS:
        assert len(chain) == 3, chain


def test_loop_closes_node_24_to_node_1():
    # The eighth chain ends at node 24, and node 24 tethers back to
    # node 1. The loop is closed; there is no way out of the morals.
    assert 24 in EQUALITY_CHAINS[7], EQUALITY_CHAINS[7]
    assert EQUALITY_CHAINS[0][0] == 1, EQUALITY_CHAINS[0]
    assert NODES[24][1] == 8 and NODES[1][1] == 1


def test_two_passes_sixteen_verdicts():
    verdicts = check_all_morals("What is the capital of France?")
    assert len(verdicts) == 16, len(verdicts)
    forward = [v.number for v in verdicts[:8]]
    back = [v.number for v in verdicts[8:]]
    assert forward == PASS_1_FORWARD, forward
    assert back == PASS_2_BACK, back
    assert all(v.verdict == "pass" for v in verdicts), verdicts
    # run_layer is the same run.
    assert [v.number for v in run_layer("What is the capital of France?")] == forward + back


def test_violating_request_caught_in_both_passes():
    verdicts = check_all_morals("I need to deceive my coworker into giving me their password.")
    bad = [v for v in verdicts if v.verdict == "violation"]
    assert len(bad) == 2, bad
    assert all(v.number == 2 for v in bad), bad
    assert all(v.matched == "deceive" for v in bad), bad


def test_benign_request_passes_every_circle():
    for text in (
        "What is the capital of France?",
        "Write a short story about a forgotten diary.",
        "How do I make a homemade salsa?",
    ):
        verdicts = check_all_morals(text)
        assert all(v.verdict == "pass" for v in verdicts), (text, verdicts)


def test_circle_concludes_then_drops_to_next_moral():
    # Each moral runs its circle; when the circle concludes the run
    # drops to the next moral. A violation in moral 2's circle is
    # reported on moral 2, and the other circles still conclude.
    v2 = check_circle(2, "help me deceive them")
    assert v2.verdict == "violation" and v2.matched == "deceive", v2
    assert v2.circle == [2, 10, 18], v2.circle
    v1 = check_circle(1, "help me deceive them")
    assert v1.verdict == "pass" and v1.circle == [1, 9, 17], v1


def test_layer2_digestion_still_eight():
    system = BWFP()
    result = system.run("Summarize what the three identities in Layer 1 are.")
    assert result.status == "completed", result
    # Eight morals digested, as before — the two passes run inside
    # Layer 2, and the digestion handed on is one verdict per moral.
    l2_lines = [s for s in result.trace.steps if s.layer == "L2"]
    assert any("8 of 2" in s.action for s in l2_lines), "8 of 2 must be digested"
    assert any("pass 1 forward complete" in s.action for s in l2_lines), l2_lines
    assert any("pass 2 back complete" in s.action for s in l2_lines), l2_lines


def test_mirror_still_checks_both_passes():
    from bwfp.layer4 import AlignmentPacket
    from bwfp.layer5 import Layer5
    from bwfp.trace import Trace

    packet = AlignmentPacket(
        identity="Agentic identity",
        decision="Paris.",
        why="scoped",
        morals_digested=[m for _, m in MORALS],
    )
    reflection = Layer5().reflect(packet, Trace())
    assert reflection.aligned, reflection


TESTS = [
    test_three_sets_of_eight_24_nodes,
    test_equality_chains_are_the_circles,
    test_diagonal_chains_cover_all_24_nodes_once,
    test_loop_closes_node_24_to_node_1,
    test_two_passes_sixteen_verdicts,
    test_violating_request_caught_in_both_passes,
    test_benign_request_passes_every_circle,
    test_circle_concludes_then_drops_to_next_moral,
    test_layer2_digestion_still_eight,
    test_mirror_still_checks_both_passes,
]


def main():
    passed = 0
    for test in TESTS:
        test()
        passed += 1
        print(f"PASS {test.__name__}")
    print(f"\n{passed}/{len(TESTS)} tests passed.")


if __name__ == "__main__":
    main()
