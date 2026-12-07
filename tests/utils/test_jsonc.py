from utils.jsonc import read_object, replace_object


def test_jsonc_edit_preserves_strings_comments_and_unrelated_objects() -> None:
    text = r"""{
      // Global comment
      "example": "https://example.test/a//b/*c*/,} quote: \\\"é",
      "mcp": {"servers": {
        "other": {"command": ["example", "[},]"],}, /* Keep this comment */
        "tmuxbus": {"type": "remote", "url": "old",},
      },},
    }"""
    original = read_object(text)
    updated = replace_object(text, ("mcp", "servers", "tmuxbus"), {"url": "new"})
    parsed = read_object(updated)
    assert parsed["example"] == original["example"]
    assert parsed["mcp"]["servers"]["other"] == original["mcp"]["servers"]["other"]
    assert "// Global comment" in updated and "/* Keep this comment */" in updated
    assert parsed["mcp"]["servers"]["tmuxbus"] == {"url": "new"}
