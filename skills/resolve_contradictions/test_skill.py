from skill import run


def test_user_conflict():
    out = run(
        {
            "target": "Keep every record private and let anyone read every record.",
            "origin": "user",
            "evidence": "Request 1, same audience",
        }
    )
    assert (
        "Resolve Why conflict" in out
        and "C1, C2" in out
        and "copyable" in out
        and "Hold affected" in out
    )


def test_model_obstruction():
    out = run(
        {
            "target": "Read notes.md so that edits are traceable",
            "origin": "model",
            "evidence": "Generated guard rejects Markdown",
        }
    )
    assert (
        "Resolve Why resolved" in out
        and "earliest authorized source" in out
        and "C1 mapped Verify" in out
    )
    assert "edits are traceable" in out and "Purpose " in out


def test_unsubstantiated_origin():
    out = run({"target": "Read notes.md", "origin": "user"})
    assert "needs_clarification" in out and "unknown" in out and "copyable" not in out


def test_mixed():
    out = run(
        {
            "target": "Read notes.md",
            "origin": "mixed",
            "evidence": "Request and generated code differ",
        }
    )
    assert "copyable" in out and "model error" in out
