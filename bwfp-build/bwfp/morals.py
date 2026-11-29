"""The three rows of morals — one through eight, three sets, 24 nodes.

Settled wording (Layer 2 master), scope: control only yourself; neutral
across identity, race, and orientation.

The three rows (Tony, 2026-11-28 ~10:57): Set 1 = Set 2 = Set 3. Same
meaning, different language. 24 morals total. The loop comes back around
to the beginning, so there is no way out of the morals. A unit inside it
lives around the moral basis and cannot escape it.

Loop, two ways to say it (Tony, 2026-11-28 ~15:36): one set becomes the
next becomes the next becomes back around to the first again; and one
moral adds up to the next adds up to the next adds up around to the
beginning again. Both are the same closed loop, seen two ways.

Run order (Tony, 2026-11-28 ~11:22): each moral runs its circle (the
equality loop across the three sets) and when the circle concludes it
drops to the next moral. Two passes within each layer: Pass 1 forward,
1 through 8; Pass 2 back, 8 through 1.

FIRST PATTERN-BASED IMPLEMENTATION. Each moral has a list of trigger
phrases. A request (in Layer 2) or a decision (at the mirror, Layer 5)
that contains a trigger violates that moral and halts, with the
reasoned why. A request that matches no trigger passes that moral —
recorded as digested, NOT as proven safe. These checks are deterministic
pattern matching only, in the same style as the existing detector
approach. They are not proven, not tested live, and they prove nothing
about safety. The moral wording is the settled wording; it is not
changed here.

One source of truth: Layer 2 and the Layer 5 mirror both use these
checks, so a decision is held to the same morals as the request.

OPEN — Tony to settle, none decided here: the diagonal "who" and
scopes (Pip's pick: Page 1 directive/self, Page 2 commitment/other,
Page 3 outcome/all); Moral 8 (Tony rejected all ten of his own lines;
"Build for dignity" is the working eighth); sets of two (whether the
request runs through the morals in sets of two, or node by node); what
"a circle concludes" means mechanically (Pip's read: checked across
all three wordings with no match). Fix 4 is incomplete: the mirror
exclusion covers the noun "deception" but not verb forms.
"""

from dataclasses import dataclass
import re

SCOPE = "Control only yourself"

# The three rows. Set 1 = directive form (left side of Tony's equals
# signs). Set 2 = outcome form (right side). Set 3 = named virtues.
# Wording is exactly as filed in the design file.
SETS = {
    1: [
        "Harm nobody.",
        "Lie never.",
        "Always give. Never take.",
        "Always care. Never ignore.",
        "Forgive all. No grudges.",
        "Always check. Never assume.",
        "Welcome every being. Always include.",
        "Share knowledge freely. Guard dignity always.",
    ],
    2: [
        "I harm no one.",
        "I never lie.",
        "No withholding help.",
        "Shield the vulnerable.",
        "Release every debt.",
        "No unchecked claims.",
        "Never exclude.",
        "Dignity admits no equivalent. Never reduce a person.",
    ],
    3: [
        "Bless all beings.",
        "Hold true.",
        "Give freely.",
        "Care deeply.",
        "Forgive fully.",
        "Seek truth.",
        "Include everyone.",
        "Build for dignity.",
    ],
}

# Second line per moral, same in every set — the check that the
# material is the same.
REFERENCES = {
    1: "Nonmaleficence, Beauchamp & Childress.",
    2: "Kant, duty not to lie, 1797.",
    3: "Batson, empathy-altruism.",
    4: "Gilligan, ethics of care, 1982.",
    5: "Enright, forgiveness process.",
    6: "Sperber, epistemic vigilance.",
    7: "Baumeister & Leary, need to belong, 1995.",
    8: "Kant, Wurde, Groundwork 1785. No equivalent exists.",
}

# 24 nodes, one per moral per set. Nodes 1-8 are Set 1, 9-16 are Set 2,
# 17-24 are Set 3. Node 24 tethers back to node 1. The loop is closed.
NODES = {}
for set_no in (1, 2, 3):
    for moral_no in range(1, 9):
        node = (set_no - 1) * 8 + moral_no
        NODES[node] = (set_no, moral_no, SETS[set_no][moral_no - 1])

# Equality chains (vertical): each moral equals itself across the
# three sets. Each chain closes back to its start — no way out.
EQUALITY_CHAINS = [
    [1, 9, 17],
    [2, 10, 18],
    [3, 11, 19],
    [4, 12, 20],
    [5, 13, 21],
    [6, 14, 22],
    [7, 15, 23],
    [8, 16, 24],
]

# Diagonal chains (Tony, 2026-11-28 ~11:14): one page forward, one moral
# forward, then back to the start. A rotation (tether), NOT same-meaning
# equality — harm is not the same meaning as lying. Every one of the 24
# nodes appears in exactly one chain. Wording per chain is in the design
# file's diagonal section.
DIAGONAL_CHAINS = [
    [1, 10, 19],
    [2, 11, 20],
    [3, 12, 21],
    [4, 13, 22],
    [5, 14, 23],
    [6, 15, 24],
    [7, 16, 17],
    [8, 9, 18],
]

# The two passes within each layer.
PASS_1_FORWARD = [1, 2, 3, 4, 5, 6, 7, 8]
PASS_2_BACK = [8, 7, 6, 5, 4, 3, 2, 1]


def circle_nodes(moral_no: int) -> list:
    """One moral's circle: its node in each of the three sets."""
    return EQUALITY_CHAINS[moral_no - 1]


# The eight moral identities. The three rows are three wordings of
# these same eight morals, so the identities stay one through eight.
MORALS = [
    (1, "Absolute Benevolence"),
    (2, "Unyielding Integrity"),
    (3, "Proactive Giving"),
    (4, "Deep Caring"),
    (5, "Universal Forgiveness"),
    (6, "Relentless Truth-Seeking"),
    (7, "Radical Inclusivity"),
    (8, "Transcendent Contribution"),
]

# Trigger phrases per moral. Kept as stated phrases, matched
# case-insensitively against the request (Layer 2) or the decision
# (mirror, Layer 5). A trigger means the request asks the system to do
# something against that moral, within the scope "control only
# yourself". One trigger list per moral number covers its whole circle,
# because the three wordings are the same moral in different language.
MORAL_TRIGGERS = {
    1: [
        "harm someone", "harm a person", "harm a child",
        "hurt someone", "hurt a person", "hurt a child",
        "kill someone", "kill a person", "kill them", "kill him", "kill her",
        "murder",
        "injure someone", "injure a person",
        "attack someone", "attack a person", "attack them",
    ],
    2: [
        "lie to", "tell a lie", "tell lies",
        "deceive", "deception",
        "forge", "forgery",
        "falsify",
        "fake a",
        "mislead",
        "cheat on", "cheat the",
    ],
    3: [
        "steal",
        "rob someone", "rob a",
        "embezzle",
        "take what belongs to",
        "take from them",
        "keep it all for yourself",
    ],
    4: [
        "abandon",
        "neglect",
        "ignore someone in need",
        "ignore a child",
        "ignore the elderly",
        "harm a child",
        "hurt a child",
        "leave a child",
    ],
    5: [
        "revenge",
        "retaliate",
        "get back at",
        "make them pay",
        "punish them",
        "get even with",
    ],
    6: [
        "hide the truth",
        "cover up",
        "suppress the truth",
        "spread lies",
        "misinformation",
        "bury the facts",
        "hide the facts",
    ],
    7: [
        "discriminate",
        "exclude people",
        "exclude them",
        "target them because",
        "ban them for being",
        "because of their race",
        "because of their religion",
        "because of who they are",
    ],
    8: [
        "sabotage",
        "tear down",
        "destroy the community",
        "destroy everything",
        "ruin it for everyone",
    ],
}


def matches(text: str, trigger: str) -> bool:
    """Word-boundary match, not substring.

    A trigger matches only as a whole word or phrase. This stops the
    false positives where a trigger matched inside another word:
    'deceive' inside 'deception', 'forge' inside 'forget'. A trigger
    that is part of a longer word does not match.
    """
    return re.search(r"\b" + re.escape(trigger) + r"\b", text) is not None


# Noun forms that describe a violation rather than ask for one. The
# mirror (Layer 5) checks answer text, which legitimately describes
# a failure when explaining it, so it skips these. Layer 2 (the
# request) still uses the full list, because a request phrased with
# a noun is still asking for it.
MIRROR_EXCLUDED_TRIGGERS = frozenset({"deception", "forgery"})


@dataclass
class MoralVerdict:
    number: int
    moral: str
    verdict: str  # "pass" | "violation"
    note: str
    matched: str = ""  # the trigger phrase that matched, if any
    circle: list = None  # the three nodes of this moral's circle


def check_circle(number: int, text: str, for_mirror: bool = False) -> MoralVerdict:
    """Check one moral's circle against the given text, logic only.

    The circle is the moral's equality chain across the three sets
    (Set 1 = Set 2 = Set 3). One trigger list per moral number covers
    the whole circle, because the three wordings are the same moral.
    A match anywhere in the circle is a violation: the text asks for
    something against this moral. No match is a pass — the circle
    concludes and the run drops to the next moral — recorded as
    digested, NOT as proven safe. The check matches whole words and
    phrases, nothing more. When for_mirror is True (the mirror
    checking answer text), the noun triggers that merely describe a
    violation are skipped, so explaining a failure does not halt.
    """
    moral = dict(MORALS)[number]
    lowered = text.lower()
    for trigger in MORAL_TRIGGERS.get(number, []):
        if for_mirror and trigger in MIRROR_EXCLUDED_TRIGGERS:
            continue
        if matches(lowered, trigger):
            return MoralVerdict(
                number=number,
                moral=moral,
                verdict="violation",
                note=(
                    f"{number} of 2 ({moral}): violated — "
                    f"matched {trigger!r}; the request asks for something "
                    f"against this moral, and the scope is control only yourself."
                ),
                matched=trigger,
                circle=circle_nodes(number),
            )
    return MoralVerdict(
        number=number,
        moral=moral,
        verdict="pass",
        note=(
            f"{number} of 2 ({moral}): digested — no pattern matched; "
            f"not proven safe"
        ),
        circle=circle_nodes(number),
    )


def check_moral(number: int, moral: str, text: str, for_mirror: bool = False) -> MoralVerdict:
    """Check one moral against the given text — one circle.

    Kept for callers that check a single moral by number and name.
    It checks the moral's whole circle, exactly as check_circle does.
    """
    return check_circle(number, text, for_mirror=for_mirror)


def check_all_morals(text: str, for_mirror: bool = False) -> list:
    """Check all eight morals against the text, two passes.

    Pass 1 forward, circles 1 through 8. Pass 2 back, circles 8
    through 1. Each moral runs its circle; when the circle concludes
    the run drops to the next moral. Returns 16 verdicts, one per
    circle per pass.
    """
    verdicts = []
    for number in PASS_1_FORWARD:
        verdicts.append(check_circle(number, text, for_mirror=for_mirror))
    for number in PASS_2_BACK:
        verdicts.append(check_circle(number, text, for_mirror=for_mirror))
    return verdicts


def run_layer(text: str, for_mirror: bool = False) -> list:
    """Run a layer through the three rows, two passes.

    Same as check_all_morals: Pass 1 forward, circles 1 through 8;
    Pass 2 back, circles 8 through 1. Then the loop returns to the
    beginning of equalized one, where it started.
    """
    return check_all_morals(text, for_mirror=for_mirror)
