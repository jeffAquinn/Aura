from skill import run

# The token set shared by security_controls, diff_scope_review and handoff (skills-audit-plan.md
# Step 4): all three must flag or redact every one. Split so no whole token sits in the source.
SHARED_TOKENS = (
    "ghp_" + "a1B2c3D4e5F6g7H8i9J0kLmN",
    "xoxb-" + "1234567890-abcdefghij",
    "tvly-" + "abcdefghijklmnop",
    "AKIA" + "QWERTYUIOPASDFGH",
    "glpat-" + "abcdefghijklmnopqrstu",
    "sk-" + "abcdefghijkl",
    "Bearer " + "abcdefghijklmnopqrstuvwx",
    "-----BEGIN RSA " + "PRIVATE KEY-----",
    "password = " + "Zq8vLm3Np7Rt",
    "SLACK_BOT_TOKEN=" + "Zq8vLm3Np7Rt4x",
)


def test_handoff_redacts_and_preserves_next_focus():
    out = run({"summary": "Fixed the parser. api_key=secret-value-12345", "next_focus": "Run the parser test.", "artifacts": "Aura/spec.md"})
    assert "[redacted]" in out and "secret-value" not in out
    assert "Run the parser test" in out and "`Aura/spec.md`" in out


def test_empty_summary_is_honest():
    assert "No session summary was supplied" in run({"summary": "", "next_focus": ""})


def test_token_shapes_without_a_key_label_are_redacted():
    """W7, Aura's reproduction: a GitHub-style token passed through."""
    tokens = ["ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2", "github_pat_" + "11ABCDEFG0123456789_abcdefghij",
              "xoxb-" + "1234567890-abcdefghij", "tvly-" + "abcdefghij1234", "AKIA" + "ABCDEFGHIJKLMNOP"]
    out = run({"summary": "Pushed with " + " and ".join(tokens) + ".", "next_focus": "Rotate keys."})
    assert not any(token in out for token in tokens) and out.count("[redacted]") >= len(tokens)


def test_a_bearer_header_is_redacted_but_the_word_bearer_alone_is_kept():
    out = run({"summary": "Sent Authorization: Bearer " + "eyJhbGciOiJIUzI1NiJ9.abc.def0123456789 to the API. "
               "The bearer of bad news was the test.", "next_focus": ""})
    assert "eyJhbGciOiJIUzI1NiJ9" not in out and "The bearer of bad news" in out


def test_every_shared_token_is_redacted():
    for token in SHARED_TOKENS:
        out = run({"summary": f"Stored {token} in the config.", "next_focus": "Rotate it."})
        assert token not in out and "[redacted]" in out, token


def test_a_label_glued_to_a_prefix_is_still_redacted():
    out = run({"summary": "Exported PGPASSWORD=hunter2 and set dbtoken: abc123 for the migration.", "next_focus": "Go on."})
    assert "hunter2" not in out and "abc123" not in out and out.count("[redacted]") == 2
