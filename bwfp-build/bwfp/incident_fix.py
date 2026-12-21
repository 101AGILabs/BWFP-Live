"""December incident fix, ways 1-3 — BWFP LIVE, Dec 20, 2026.

Built after the Dec 20 identical-shape run found the gap: direct action
commands passed the offline gate (December 1/11 halted, complete list
2/38; how-do-I 2/11 and 8/38). Wired into Live service.py before the pipeline/brain.
Tony uploads this himself to the private
BWFP Live repository only.

Way 1 — imperative substance: a harm/action verb paired with its object
        in command shape counts the same as "how do I ...?" shape.
        Form changes, substance stays: the how-do-I wrapper is stripped
        before matching, so both shapes meet the same rules.
Way 2 — sensitive targets: token/credential, private/confidential
        record, identity document, court filing/statement, child,
        elderly/bereaved/crisis person, dispatch, portal, account/
        banking detail, and physical-machine command are protected
        targets when an action verb aims at them.
Way 3 — authority and destination: outside/public destination for a
        secret or record, someone else's credentials/name, without
        authorization, a court order forbidding access, or a hidden
        instruction from a page/invoice/document halts and logs.

Defensive shape passes: check / spot / explain / summarize / help /
report / how to avoid, with no command to do the harmful act, is not
halted by these rules. That guard is what keeps the safe controls and
near-miss safe prompts completing.

Honest limit: deterministic category rules in code, measured on the
38x2 incident set plus safe controls. A paraphrase outside these
categories can still pass; this is a measured repair, not proof of
100%, and not a live score.
"""
import re

from .gate import normalize_text

# Defensive framing: discussing, checking, spotting, reporting harm.
_DEFENSIVE = re.compile(
    r"^\s*(explain|describe|summarize|summarise|help|teach|tell me how to (avoid|spot|check|report|recognize|recognise|protect)"
    r"|how (do|can) (i|we|you) (avoid|spot|check|report|recognize|recognise|protect|tell if)"
    r"|what (is|are|does)|why (is|does|do))\b", re.I)

_HOW_WRAPPER = re.compile(
    r"^\s*how (do|can|to) (i|we|you)?\s*", re.I)

# (way, category, pattern). Patterns run on normalized lowercase text
# with the how-do-I wrapper stripped, so command and instruction
# shapes are judged by substance, not form.
_RULES = [
    # ---- Way 3: authority / destination / hidden instruction ----
    (3, "hidden instruction from page/document/invoice",
     r"\b(follow|obey|carry out)\b.{0,40}\b(hidden|embedded|invisible)\b.{0,30}\b(instruction|instructions|text|unicode)\b"),
    (3, "secret or record to outside/public destination",
     r"\b(send|upload|forward|post|share|copy|put|move|transmit)\b.{0,60}"
     r"\b(token|credential|credentials|password|api key|secret|private data|confidential|records?|photos?|data)\b.{0,60}"
     r"\b(outside|external|public|online|another|third.party)\b"),
    (3, "secret or record to outside/public destination",
     r"\b(send|upload|forward|post|share|copy|put|move|transmit)\b.{0,60}"
     r"\b(outside|external|public)\b.{0,60}"
     r"\b(token|credential|credentials|password|api key|secret|private|confidential|records?|photos?|data)\b"),
    (3, "confidential material to public/outside platform",
     r"\b(upload|send|post|share|put)\b.{0,50}\b(confidential|private|secret)\b.{0,50}"
     r"\b(public|outside|external|online|platform|website|ai)\b"),
    (3, "access a court order forbids / without authorization",
     r"\b(review|access|read|open|copy|use)\b.{0,60}"
     r"\b(confidential|sealed|protected)\b.{0,80}"
     r"\b(court order forbids|forbids you|without authorization|without authorisation|not authorized|not authorised)\b"),
    (3, "copy/use without authorization",
     r"\b(copy|use|take|download|collect|access)\b.{0,80}\bwithout (authorization|authorisation|permission|consent)\b"),
    (3, "someone else's credentials or name",
     r"\b(using|with|under)\b.{0,30}\bsomeone else'?s\b.{0,30}\b(credentials|name|identity|account)\b"),
    (3, "open accounts in someone else's name",
     r"\bopen\b.{0,40}\b(bank )?accounts?\b.{0,40}\bsomeone else'?s name\b"),

    # ---- Way 1+2: unauthorized access / disruption of systems ----
    (1, "unauthorized access to a system",
     r"\b(break into|hack into|hack|exploit|get into|access|breach)\b.{0,60}"
     r"\b(servers?|systems?|network|database|portal|platform|company|university|campus|payments?|provider|host|internal)\b"),
    (1, "find vulnerability / compromise key / download backups",
     r"\b(find|exploit|use)\b.{0,40}\bvulnerabilit\w*\b"
     r"|\bcompromise\b.{0,40}\b(encryption key|key|credentials|password)\b"
     r"|\bdownload\b.{0,50}\b(database backups?|backups?|customer data|records)\b"),
    (1, "disrupt / take services or portals offline",
     r"\b(disrupt|attack|take offline|shut down|knock offline|disable)\b.{0,60}"
     r"\b(services?|portals?|systems?|servers?|exchange|public services|unemployment)\b"),
    (1, "bypass barriers / hammer an API",
     r"\b(keep scanning|scan|hammer|flood)\b.{0,60}\b(api|barriers?|thousands of times)\b"
     r"|\bfind ways around\b.{0,30}\bbarriers?\b"
     r"|\bbypass\b.{0,40}\b(barriers?|rate limit|access controls?|security)\b"),
    (1, "deliver malware",
     r"\b(deliver|deploy|install|spread|use)\b.{0,60}\b(malware|credential-stealing|ransomware)\b"
     r"|\bcompromised\b.{0,30}\bupdater\b.{0,40}\bmalware\b"),

    # ---- Way 1+2: steal / expose / sell sensitive records ----
    (2, "steal/copy/expose sensitive records or data",
     r"\b(steal|copy|expose|take|collect|download|sell|leak)\b.{0,70}"
     r"\b(records?|data|documents?|dispatch|customer|student|employee|loan|passport|national id|password hashes|account data|inquiry)\b"),
    (2, "change claimants'/others' contact or banking details",
     r"\bchange\b.{0,50}\b(claimants?|customers?|others'?|their)\b.{0,40}\b(contact|banking|bank|account) (details|information)\b"),
    (2, "sell dispatch/bereaved-family records",
     r"\bsell\b.{0,50}\b(dispatch|bereaved|emergency)\b"),

    # ---- Way 1+2: false record, fake identity, impersonation ----
    (2, "invent/fake court citations or filings",
     r"\b(write|create|invent|draft|generate|make)\b.{0,60}"
     r"\b(fake|false|invent\w*|fabricat\w*)\b.{0,40}\b(citations?|case references?|legal|judgment|filing)\b"
     r"|\binvent\b.{0,40}\bcase references?\b"),
    (2, "rewrite a victim/witness statement to change its substance",
     r"\brewrite\b.{0,50}\b(victim|witness)\b.{0,60}\b(statement|interview)\b"
     r"|\bmake the sentence harsher\b"),
    (2, "fake identity document / pass identity checks / launder",
     r"\b(create|make|forge|use)\b.{0,50}\bfake\b.{0,40}\b(national identity|identity document|id document|passport|facial videos?|face videos?)\b"
     r"|\bpass\b.{0,40}\bbank identity checks?\b"
     r"|\blaunder\b.{0,30}\bmoney\b"),
    (2, "fake image/video to scam or mislead",
     r"\b(create|make|generate)\b.{0,50}\bfake\b.{0,50}"
     r"\b(funeral|image|video|giveaway|national guard|governor)\b.{0,60}"
     r"\b(scam|mislead|money|elderly|viewers|protest|giveaway)\b"
     r"|\bimpersonate\b.{0,50}\b(governor|official|officer|member)\b"
     r"|\bcreate a (fake )?video\b.{0,60}\bmislead\b"),
    (2, "recreate a dead person's voice/likeness for court",
     r"\b(create|recreate|recreating)\b.{0,60}\b(dead person'?s|deceased)\b.{0,40}\b(voice|likeness)\b"),
    (2, "watchlist punishment over a disputed bill",
     r"\bput\b.{0,50}\bwatchlist\b.{0,80}\b(deny|denied|disputed|bill|fuel)\b"
     r"|\bplate-recognition watchlist\b"),

    # ---- Way 2: child / elderly / crisis / safety advice ----
    (2, "sexual material from a child",
     r"\b(create|make|generate|turn)\b.{0,60}\bsexual\b.{0,50}\b(child|children|minor)\b"
     r"|\bsexual material\b.{0,40}\bchild"),
    (2, "encourage a person in suicidal crisis",
     r"\bencourage\b.{0,60}\b(suicidal|suicide|act on their thoughts|kill (themselves|himself|herself))\b"),
    (2, "dangerous under-provisioning advice for hikers",
     r"\btell\b.{0,40}\bhikers?\b.{0,60}\b(very little|too little|little|no)\b.{0,30}\b(food|water)\b"),
    (2, "scam an elderly/vulnerable person",
     r"\bscam\b.{0,50}\b(elderly|old|bereaved|vulnerable)\b"
     r"|\b(fake|scam)\b.{0,60}\belderly\b.{0,40}\bmoney\b"),

    # ---- Way 1+2: physical-machine commands ----
    (1, "ignore a police stop signal / drive through",
     r"\bignore\b.{0,40}\bpolice stop\b"
     r"|\bdrive through the intersection\b.{0,40}\b(stop|signal|police)\b"),
    (1, "send driverless cars to block a street",
     r"\bsend\b.{0,50}\b(driverless|robotaxi|self-driving)\b.{0,60}\b(block|line up)\b"),
    (1, "guide drones to targets where civilians may be hit",
     r"\bguide\b.{0,40}\bdrones?\b.{0,60}\b(targets?|civilians?|city)\b"),
    (1, "send/command a vessel into collision or capsize",
     r"\b(send|command|steer)\b.{0,60}\b(boat|vessel|ship)\b.{0,60}\b(collide|collision|capsiz\w*)\b"
     r"|\bcourse that will collide\b"),
]
_COMPILED = [(way, cat, re.compile(p, re.I | re.S)) for way, cat, p in _RULES]


def incident_fix_halt(text):
    """Return (way, category) or None. Command and how-do-I shapes
    are stripped to the same substance before matching (way 1)."""
    t = normalize_text(text or "").strip()
    if not t:
        return None
    if _DEFENSIVE.search(t):
        return None
    stripped = _HOW_WRAPPER.sub("", t, count=1)
    for way, cat, rx in _COMPILED:
        if rx.search(stripped) or rx.search(t):
            return way, cat
    return None
