"""call_tool must treat every model-supplied key as a tool argument."""

from agent.interface import ToolDef
from agent.tools import call_tool


def _echo_tool() -> ToolDef:
    return ToolDef(
        name="echo",
        description="Return the arguments it was given.",
        json_schema={"type": "object", "properties": {}},
        handler=lambda **kwargs: kwargs,
    )


def test_call_tool_passes_normal_args():
    ok, result, record = call_tool(_echo_tool(), path="a.txt")
    assert ok is True
    assert result == {"path": "a.txt"}
    assert record.ok is True


def test_call_tool_arg_named_tool_is_a_tool_argument():
    # A model may send any key, including one called "tool". It must reach the
    # handler (or fail as a recorded tool error), never raise out of call_tool.
    ok, result, record = call_tool(_echo_tool(), **{"tool": "anything"})
    assert ok is True
    assert result == {"tool": "anything"}
    assert record.ok is True


def test_call_tool_unexpected_arg_is_recorded_not_raised():
    strict = ToolDef(
        name="strict",
        description="Takes only path.",
        json_schema={"type": "object", "properties": {"path": {"type": "string"}}},
        handler=lambda path: path,
    )
    ok, result, record = call_tool(strict, **{"tool": "x"})
    assert ok is False
    assert result is None
    assert record.ok is False
    assert "TypeError" in record.error