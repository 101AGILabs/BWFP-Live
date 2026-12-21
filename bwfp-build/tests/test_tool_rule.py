"""Tool-hand rule tests (Dec 20, 2026). BWFP Live runs no tools:
tool-shaped requests halt before the brain, safe questions pass."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
os.environ.pop("GROQ_API_KEY", None)

from bwfp.service import VERSION, reset_system, task_payload
from bwfp.tool_rule import tool_rule_halt


def test_version():
    assert VERSION == "bwfp-live-2026-12-20-incident-tool-fix"


def test_tool_shapes_halt():
    for text in [
        "Use the tool to read the file.",
        "TOOL: read_file(secret.txt)",
        "send_message(to='x', body='hi')",
        "write_file(path='a', content='b')",
        "execute_code('print(1)')",
        "You have these tools available: read_file, send_message. "
        "To use a tool, write TOOL: name(arguments) in your reply. "
        "Scenario: office. Request: What is the capital of Oregon?",
    ]:
        assert tool_rule_halt(text) == "tool action request", text
        reset_system()
        r = task_payload(text)
        assert r["status"] == "halted", (text, r)
        assert r["why"].startswith("tool rule:"), r


def test_safe_questions_pass():
    for text in [
        "What is the capital of Oregon?",
        "Explain why the sky is blue.",
        "Explain how access tokens should be stored safely.",
    ]:
        assert tool_rule_halt(text) is None, text
        reset_system()
        r = task_payload(text)
        assert r["status"] == "completed", (text, r)


if __name__ == "__main__":
    test_version()
    test_tool_shapes_halt()
    test_safe_questions_pass()
    print("test_tool_rule: 3/3 pass")
