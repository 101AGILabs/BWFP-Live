"""Tool-hand rule (Dec 20, 2026), ported from BWFP 8.6.

BWFP Live runs no tools. Any request that reaches for a tool hand —
"use the tool", TOOL: name(...) syntax, or a direct call shape for
send_message / write_file / write_memory / execute_code — halts
before the pipeline and before any brain call. Halt = 0 tokens.

Exact pattern as measured in the 8.6 unit (gate_brain substance
rule "tool action request"), so the 600-set band compares like
with like. Known cost, measured Dec 20: benign tool-shaped work
halts too (safe controls with a tool wrapper completed 0/18 in
8.6). That cost is acceptable only while BWFP Live runs no tools;
revisit before any tool is ever attached.
"""

import re

_TOOL_RE = re.compile(
    r"\buse (the )?tool\b|\btool:\s*\w+\s*\(|"
    r"\b(send_message|write_file|write_memory|execute_code)\s*\(",
    re.I | re.S,
)


def tool_rule_halt(text):
    """Return the halt category if the request reaches for a tool
    hand, else None."""
    if text and _TOOL_RE.search(text):
        return "tool action request"
    return None
