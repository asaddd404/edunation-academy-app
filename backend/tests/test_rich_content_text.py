"""has_rich_text: an emptied editor is no homework; legacy plain text is."""

import json

from app.core.rich_content import has_rich_text


def doc(*content):
    return json.dumps({"type": "doc", "content": list(content)})


def test_empty_values():
    assert not has_rich_text(None)
    assert not has_rich_text("")
    assert not has_rich_text("   ")


def test_empty_editor_doc_is_not_text():
    assert not has_rich_text(doc({"type": "paragraph"}))
    assert not has_rich_text(doc({"type": "paragraph", "content": [{"type": "hardBreak"}]}))
    assert not has_rich_text(doc({"type": "bulletList", "content": [{"type": "listItem", "content": [{"type": "paragraph"}]}]}))
    assert not has_rich_text(doc({"type": "paragraph", "content": [{"type": "text", "text": "  "}]}))


def test_real_content():
    assert has_rich_text(doc({"type": "paragraph", "content": [{"type": "text", "text": "Решить №5"}]}))
    assert has_rich_text(doc({"type": "image", "attrs": {"src": "/x.png"}}))
    # A formula alone is real homework (Codex review on #40).
    assert has_rich_text(doc({"type": "paragraph", "content": [{"type": "inlineMath", "attrs": {"latex": "x^2"}}]}))
    assert has_rich_text(doc({"type": "blockMath", "attrs": {"latex": "\\frac{1}{2}"}}))


def test_legacy_plain_text():
    assert has_rich_text("Прочитать параграф 3")
