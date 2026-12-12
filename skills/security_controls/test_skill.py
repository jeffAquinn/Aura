"""W8a: security_controls lists the Aura controls a diff touches, their locations, and the gaps."""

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


def patch(path, *added, start=1):
    body = "".join(f"+{line}\n" for line in added)
    return f"--- a/{path}\n+++ b/{path}\n@@ -{start},0 +{start},{len(added)} @@\n{body}"


def result(diff):
    return json.loads(run({"diff": diff}))


def controls(out):
    return {c["id"]: c for c in out["controls"]}


def test_shell_and_file_controls_are_located():
    out = result(patch("src/aura/runner.py", "import subprocess", "subprocess.run(cmd)",
                       "fd = os.open(p, os.O_NOFOLLOW)", start=10))
    found = controls(out)
    assert found["shell"]["locations"] == ["src/aura/runner.py:10", "src/aura/runner.py:11"]
    assert found["file_paths"]["locations"] == ["src/aura/runner.py:12"]
    assert not out["architect_review_required"]


def test_a_control_without_a_changed_test_is_a_gap_and_a_test_closes_it():
    lone = result(patch("src/aura/runner.py", "subprocess.run(cmd)"))
    assert any("no test" in gap for gap in lone["gaps"])
    tested = result(patch("src/aura/runner.py", "subprocess.run(cmd)")
                    + patch("tests/test_runner.py", "def test_runner(): pass"))
    assert not any("no test" in gap for gap in tested["gaps"])


def test_test_files_do_not_trigger_controls():
    out = result(patch("tests/test_runner.py", "subprocess.run(['true'])"))
    assert out["controls"] == []


def test_governor_sandbox_keychain_and_permissions_need_the_architect():
    for path, line, control in (
        ("src/aura/governor/workshop.py", "x = 1", "governor"),
        ("src/aura/developer/engines.py", "mounts.append((run_dir, '/aura-computer'))", "sandbox"),
        ("src/aura/secrets.py", "SecItemCopyMatching(query)", "keychain"),
        ("src/aura/developer/engines.py", "allowed = ['mcp__aura-computer']  # allowedTools", "permissions"),
    ):
        out = result(patch(path, line))
        assert control in controls(out), (path, control)
        assert out["architect_review_required"], (path, control)


def test_dangerous_calls_and_secrets_are_gaps():
    out = result(patch("src/aura/load.py", "data = pickle.loads(blob)", "cfg = yaml.load(text)",
                       "TOKEN = '" + "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2" + "'"))
    assert "dynamic_code" in controls(out)
    assert sum("dangerous call" in gap for gap in out["gaps"]) == 2
    assert any("secret" in gap for gap in out["gaps"])
    assert "A1b2C3d4" not in json.dumps(out)  # the secret itself is never echoed


def test_safe_load_is_not_dangerous():
    out = result(patch("src/aura/load.py", "cfg = yaml.safe_load(text)"))
    assert not any("dangerous" in gap for gap in out["gaps"])


def test_bad_input_is_reported_not_raised():
    assert result("")["valid"] is False
    assert result("not a diff")["valid"] is False
    assert result("x" * 64_001)["valid"] is False


def test_every_shared_token_is_a_possible_secret():
    for token in SHARED_TOKENS:
        out = result(patch("src/aura/config.py", f"value = {token!r}"))
        assert any("possible secret value" in gap for gap in out["gaps"]), token
        assert token not in json.dumps(out)


def test_code_that_names_a_token_is_not_a_possible_secret():
    out = result(patch("src/aura/omlx_server.py", "per_token = kv_bytes_per_token(config, bits)",
                       'token = os.environ.get("AURA_SERVER_TOKEN")'))
    assert not any("possible secret value" in gap for gap in out["gaps"])
