import json

from skill import run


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
    assert output["secrets_found"] == ["diff line 5: api_key"]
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
