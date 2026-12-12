import json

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


def result(**kwargs):
    return json.loads(run(kwargs))


def diff(path="src/a.py", body="value = 1"):
    return f"--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n-{body}\n+{body}\n"


def test_in_scope_diff_is_valid_and_bounded():
    output = result(approved_scope=["src/a.py"], diff=diff(), evidence="pytest: 1 passed")
    assert output["valid"] is True
    assert output["errors"] == []
    assert output["secrets_found"] == []


def test_missing_scope_and_malformed_diff_fail_closed():
    assert result(diff=diff())["valid"] is False
    assert result(approved_scope=["src/a.py"], diff="not a unified diff")["valid"] is False
    assert result(approved_scope=["../outside.py"], diff=diff())["valid"] is False


def test_out_of_scope_file_is_rejected():
    output = result(approved_scope=["src/a.py"], diff=diff("tests/test_a.py"))
    assert output["valid"] is False
    assert "outside approved_scope" in output["errors"][0]


def test_obvious_secrets_are_reported_without_values():
    secret_diff = diff(body='api_key = "live-value-123456789"')
    output = result(approved_scope=["src/a.py"], diff=secret_diff)
    assert output["valid"] is False
    assert output["secrets_found"] == ["src/a.py:1: api_key"]  # 1.2.0: path and line, not the diff's line
    assert "live-value" not in json.dumps(output)


def test_strong_token_patterns_are_rejected_and_placeholders_are_allowed():
    token_diff = diff(body='Authorization: Bearer abcdefghijklmnop1234')
    assert result(approved_scope=["src/a.py"], diff=token_diff)["valid"] is False
    safe = result(approved_scope=["src/a.py"], diff=diff(body='token = "example-token"'))
    assert safe["valid"] is True


def test_deletion_header_and_optional_evidence_are_supported():
    deletion = "--- a/src/a.py\n+++ /dev/null\n@@ -1 +0,0 @@\n-value = 1\n"
    output = result(approved_scope=["src/a.py"], diff=deletion)
    assert output["valid"] is True
    assert output["warnings"] == ["No verification evidence was supplied."]


def test_every_shared_token_is_flagged():
    for token in SHARED_TOKENS:
        out = result(approved_scope=["src/a.py"], diff=diff(body=f"value = {token!r}"), evidence="pytest: 1 passed")
        assert out["secrets_found"] and not out["valid"], token
        assert token not in json.dumps(out)


def test_code_that_names_a_token_or_password_is_not_a_secret():
    for body in ("per_token = kv_bytes_per_token(config, bits)", 'token = os.environ.get("AURA_SERVER_TOKEN")',
                 "password = get_password_from_keychain2()", "self.access_token = refreshed.access_token"):
        out = result(approved_scope=["src/a.py"], diff=diff(body=body), evidence="pytest: 1 passed")
        assert out["secrets_found"] == [] and out["valid"] is True, body


def test_a_value_that_only_contains_a_placeholder_word_is_still_a_secret():
    for body in ('api_key = "contest-9f8e7d6c5b4a"', 'password = "Latest2024Secure!"'):
        out = result(approved_scope=["src/a.py"], diff=diff(body=body), evidence="pytest: 1 passed")
        assert out["secrets_found"], body
    for body in ('api_key = "your_api_key_here"', 'password = "<your password>"'):
        out = result(approved_scope=["src/a.py"], diff=diff(body=body), evidence="pytest: 1 passed")
        assert out["secrets_found"] == [], body


def test_a_body_line_that_looks_like_a_header_is_read_as_a_body_line():
    """A removed "-- note" is the line "--- note"; an added "++ ..." is "+++ ...": both are hunk body."""
    sql = "--- a/db/q.sql\n+++ b/db/q.sql\n@@ -1,2 +1,2 @@\n--- note\n+++ token=Zq8vLm3Np7Rt4x\n keep\n"
    out = result(approved_scope=["db/q.sql"], diff=sql, evidence="pytest: 1 passed")
    assert "outside approved_scope" not in json.dumps(out)
    assert out["secrets_found"] == ["db/q.sql:1: token"]


def test_unquoted_secrets_with_dots_or_no_digits_are_flagged_and_dotted_names_are_not():
    for body in ("AUTH_TOKEN=" + "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.sig123",
                 "DB_PASSWORD=" + "CorrectHorseBatteryStaple", "password: " + "hunterhunterhunter"):
        out = result(approved_scope=["src/a.py"], diff=diff(body=body), evidence="pytest: 1 passed")
        assert out["secrets_found"], body
    for body in ("api_key = settings.anthropic_api_key", "secret = some-config-value.lookup(x)"):
        out = result(approved_scope=["src/a.py"], diff=diff(body=body), evidence="x")
        assert out["secrets_found"] == [], body
