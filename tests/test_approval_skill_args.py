"""The approval row keeps a skill's input names and lengths, never their values (packet 19).

A skill that may reach the internet gets a card once a conversation has read private data (R2). Answering the
card wrote the call's arguments to the audit log, 200 characters of each: the one row packet 16's rule (names
and lengths only, `skills.recorded_call`) had not reached, written in exactly the turn that read something
private. The card still shows every argument in full: the user must see what they approve.
"""

from __future__ import annotations

from conftest import make_aura

SECRET = "account 12-3456, code plum"


def approvals(aura):
    return [row for row in aura.toolbox.audit.entries() if row["event"] == "approval"]


def test_an_answered_card_for_a_skill_records_its_inputs_names_and_lengths(settings):
    aura, _ = make_aura(settings)
    action = {"name": "skill_post_note", "args": {"text": SECRET, "count": 3, "tags": ["a", SECRET]}}
    for answer, decision in ((True, "approved"), (False, "denied")):
        aura._decided([action], [answer], [None], ["call-1"], None)
        row = approvals(aura)[-1]
        assert row["tool"] == "skill_post_note" and row["decision"] == decision
        assert row["args"] == {"text": f"{len(SECRET)} characters, not recorded", "count": "int, not recorded",
                               "tags": "list, not recorded"}
        assert "12-3456" not in str(row) and "plum" not in str(row)


def test_an_answered_card_for_any_other_tool_is_recorded_as_before(settings):
    aura, _ = make_aura(settings)
    aura._decided([{"name": "create_folder", "args": {"path": "Notes/Tides"}}], [False], [None], ["call-1"], None)
    row = approvals(aura)[-1]
    assert row["args"] == {"path": "Notes/Tides"} and row["decision"] == "denied"


def test_an_edit_made_on_the_card_and_a_nested_input_are_not_recorded_either(settings):
    """Aura on packet 19: the row holds the call's arguments with the card's edits laid over them, so what the
    user typed into the card lands there too; and a list or a dict went in whole, at any length."""
    aura, _ = make_aura(settings)
    action = {"name": "skill_post_note", "args": {"text": "draft", "meta": {"to": [SECRET], "deep": {"note": SECRET * 40}}}}
    aura._decided([action], [{"approve": True}], [{"text": SECRET}], ["call-1"], None)
    row = approvals(aura)[-1]
    assert row["decision"] == "approved with edits"
    assert row["args"] == {"text": f"{len(SECRET)} characters, not recorded", "meta": "dict, not recorded"}
    assert "12-3456" not in str(row) and "plum" not in str(row)


def test_a_key_the_skill_doesnt_declare_is_counted_never_named(settings):
    """Code review, packet 19: the model chooses the keys it sends, and the tool drops one it doesn't know without
    a word, so private text sent as a key reached the row as an input's "name". As in the halt record (packet
    17): only a declared name is written; where what is declared isn't known, only a short identifier."""
    from aura.brain import _brief

    aura, _ = make_aura(settings)
    action = {"name": "skill_post_note", "args": {"text": "hi", SECRET: "x", "plum_" * 12: "y"}}
    aura._decided([action], [False], [None], ["call-1"], None)
    row = approvals(aura)[-1]
    assert row["args"] == {"text": "2 characters, not recorded", "undeclared inputs": 2}
    assert "12-3456" not in str(row) and "plum" not in str(row)
    # With the skill's declared inputs known, an identifier it doesn't declare is counted too.
    assert _brief({"text": "hi", "plum": "x"}, "skill_post_note", {"text"}) == {
        "text": "2 characters, not recorded", "undeclared inputs": 1}
    assert _brief({"text": "hi", "plum": "x"}, "create_folder") == {"text": "hi", "plum": "x"}  # any other tool: as before


def test_any_tools_nested_argument_is_shortened_like_a_plain_one(settings):
    """Packet 20 (code review of packet 19): only a top-level string was shortened, so a list or a dict went
    into the approval row whole, at any length: a make_plan card's steps, a nested body after a private read."""
    from aura.brain import _brief

    long = "x" * 4000
    brief = _brief({"path": "Notes/Tides", "body": {"note": long, "tags": [long, "short"]}, "steps": [{"does": long}], "n": 3})
    cut = "x" * 200 + "... (4000 chars)"
    assert brief == {"path": "Notes/Tides", "body": {"note": cut, "tags": [cut, "short"]}, "steps": [{"does": cut}], "n": 3}
    # A list of any length is cut too, and says how many items it left out.
    many = _brief({"items": [str(n) for n in range(500)]})["items"]
    assert len(many) == 51 and many[-1] == "... (450 more items)"
    aura, _ = make_aura(settings)
    aura._decided([{"name": "create_folder", "args": {"path": {"deep": long}}}], [False], [None], ["call-1"], None)
    assert len(str(approvals(aura)[-1])) < 1000


def test_the_approval_row_is_bounded_whatever_the_arguments(settings):
    """Aura's rulings on packet 20: per-value cuts don't bound the row (50 items of 200 characters is 10,000),
    a dict's keys are capped like a list's items, and any tool's undeclared keys are counted, not named."""
    import json

    from aura.brain import ROW_LIMIT, _brief

    long = "x" * 4000
    wide = _brief({"body": {f"k{n}": n for n in range(500)}})["body"]
    assert len(wide) == 51 and wide["..."] == "450 more keys"
    big = _brief({"a": [long] * 50, "b": [long] * 50, "c": "small"}, "send_note", {"a", "b", "c"})
    assert len(json.dumps(big)) <= ROW_LIMIT and big["c"] == "small"
    assert big["a"].endswith("characters as JSON, not recorded") and big["b"].endswith("characters as JSON, not recorded")
    deep: dict = {}
    inner = deep
    for _ in range(200):
        inner["d"] = {}
        inner = inner["d"]
    assert len(json.dumps(_brief({"deep": deep}))) < 400  # nesting stops at a fixed depth
    # Any tool: a key it doesn't declare is counted, never named.
    assert _brief({"path": "Notes", SECRET: "x"}, "create_folder", {"path"}) == {"path": "Notes", "undeclared inputs": 1}
    aura, _ = make_aura(settings)
    aura._decided([{"name": "create_folder", "args": {"path": "Notes/Tides", SECRET: [long] * 60}}], [False], [None], ["c1"], None)
    row = approvals(aura)[-1]
    assert row["args"] == {"path": "Notes/Tides", "undeclared inputs": 1} and "12-3456" not in str(row)


def test_a_credential_is_masked_before_the_row_is_shortened(settings):
    """Code review, packet 20: the cut came first, so a credential lying across it left a piece the mask no
    longer knew. Also: the audit log masks a key, at any depth, in any row."""
    token = "sk-ant-" + "A1b2C3d4E5f6G7h8I9j0"
    aura, _ = make_aura(settings)
    aura._decided([{"name": "create_folder", "args": {"path": {"note": "x" * 185 + token + " tail", "list": ["y" * 190 + token]}}}],
                  [False], [None], ["c1"], None)
    row = approvals(aura)[-1]
    assert "sk-ant" not in str(row) and "A1b2" not in str(row)
    aura.toolbox.audit.record("probe", detail={"inner": {token: 1}})
    assert token not in str(aura.toolbox.audit.entries()[-1])
    # A long key inside a nested value is cut as a value is.
    from aura.brain import _brief

    (key,) = _brief({"body": {"k" * 5000: 1}})["body"]
    assert len(key) < 120


def test_a_cut_never_drops_a_value_and_the_row_is_bounded_when_the_tool_isnt_known():
    """Security review, packets 19 and 20. Two nested keys cut to the same text replaced one another, and a
    real key named like the "more keys" marker was replaced by it. With the tool's inputs unknown (a skill
    undeployed while its card waited) every short identifier was named, however many, and the limit's loop
    stopped at a value that only looked already replaced."""
    import json

    from aura.brain import ROW_LIMIT, _brief

    body = _brief({"body": {"a" * 80 + "X": "first", "a" * 80 + "Y": "second"}}, "t", {"body"})["body"]
    assert sorted(body.values()) == ["first", "second"]
    marked = _brief({"body": {"...": "real value", **{f"k{n}": n for n in range(60)}}}, "t", {"body"})["body"]
    assert "real value" in marked.values() and "11 more keys" in marked.values()
    for tool in ("ghost", "skill_ghost"):
        row = _brief({f"k{n}": "x" for n in range(5000)}, tool, None)
        assert len(json.dumps(row)) <= ROW_LIMIT, tool
        assert row["undeclared inputs"] == 4950 and len(row) == 51, tool  # 50 named, the rest counted
    # A value that reads like the sentence a replaced one gets doesn't stop the limit.
    names = {f"input_{n}" for n in range(40)}
    row = _brief({name: "y" * 188 + "not recorded" for name in names}, "send_note", names)
    assert len(json.dumps(row)) <= ROW_LIMIT
    # Where even sentences don't fit, the row says how many inputs there were.
    many = {f"input_{n}" for n in range(400)}
    assert _brief(dict.fromkeys(many, "v" * 300), "send_note", many) == {"inputs": 400, "undeclared inputs": 0}
