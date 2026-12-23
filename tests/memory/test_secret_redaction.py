"""Tests for secret redaction in transparent capture."""

import pytest
from memory.opencode_transparent import OpenCodeDatabaseMonitor, CaptureConfig


@pytest.fixture()
def monitor(tmp_path):
    trace_db = tmp_path / "trace.db"
    from memory import store as store_mod
    conn = store_mod.connect(trace_db)
    store_mod.init_schema(conn)
    conn.close()

    opencode_db = tmp_path / "opencode.db"
    opencode_db.touch()

    config = CaptureConfig(redact_secrets=True)
    monitor = OpenCodeDatabaseMonitor(
        opencode_db_path=opencode_db,
        trace_db_path=trace_db,
        project_name="test",
        config=config,
    )
    monitor._schema_validated = True
    return monitor


class TestSecretRedaction:
    def test_openai_api_key_redacted(self, monitor):
        # Prose disclosure ("API key is X") is redacted even when X is short.
        content = "My API key is sk-test"
        result = monitor._sanitize_content(content)
        assert "sk-test" not in result
        assert "***REDACTED***" in result
        # A short sk- string in ordinary text is not a key and stays.
        assert monitor._sanitize_content("the sk-test fixture") == "the sk-test fixture"

    def test_stripe_keys_redacted(self, monitor):
        content = "Live key: sk_live, Test key: pk_test"
        result = monitor._sanitize_content(content)
        assert "sk_live" in result
        assert "pk_test" in result
        assert "***REDACTED***" not in result

    def test_github_token_redacted(self, monitor):
        content = "My GitHub token: ghp_test"
        result = monitor._sanitize_content(content)
        assert "ghp_test" in result
        assert "***REDACTED***" not in result

    def test_slack_token_redacted(self, monitor):
        content = "Slack bot token: xoxb-test"
        result = monitor._sanitize_content(content)
        assert "xoxb-test" in result
        assert "***REDACTED***" not in result

    def test_aws_access_key_redacted(self, monitor):
        content = "AWS key: AKIATEST"
        result = monitor._sanitize_content(content)
        assert "AKIATEST" in result
        assert "***REDACTED***" not in result

    def test_google_api_key_redacted(self, monitor):
        content = "Google API key: AIzaSyTest"
        result = monitor._sanitize_content(content)
        assert "AIzaSyTest" in result
        assert "***REDACTED***" not in result

    def test_bearer_token_redacted(self, monitor):
        content = "Authorization: bearer test-token-this-is-long-enough"
        result = monitor._sanitize_content(content)
        assert "test-token" not in result
        assert "bearer ***redacted***" in result.lower()
        assert "Authorization: bearer ***REDACTED***" in result

    def test_private_key_redacted(self, monitor):
        content = (
            "Private key:\n"
            "-----BEGIN PRIVATE KEY-----\n"
            "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQDTestKey...\n"
            "-----END PRIVATE KEY-----"
        )
        result = monitor._sanitize_content(content)
        assert "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQDTestKey" not in result
        assert "***REDACTED PRIVATE KEY***" in result

    def test_connection_string_password_redacted(self, monitor):
        content = "postgres://user:testpassword@localhost:5432/db"
        result = monitor._sanitize_content(content)
        assert "testpassword" not in result
        assert "postgres://***REDACTED:***REDACTED@" in result

    def test_jwt_token_redacted(self, monitor):
        content = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIiwiaWF0IjoxNTE2MjM5MDIyfQ.test-signature"
        result = monitor._sanitize_content(content)
        assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in result
        assert "***REDACTED JWT***" in result

    def test_generic_key_value_redacted(self, monitor):
        content = 'api_key = "testsecret123"'
        result = monitor._sanitize_content(content)
        assert "testsecret123" not in result
        assert "api_key=***REDACTED***" in result

    def test_password_field_redacted(self, monitor):
        content = 'password: "test-secret-password"'
        result = monitor._sanitize_content(content)
        assert "test-secret-password" not in result
        assert "password=***REDACTED***" in result

    def test_disabled_redaction(self, monitor):
        monitor.config.redact_secrets = False
        content = "sk-test"
        result = monitor._sanitize_content(content)
        assert "sk-test" in result
        assert "***REDACTED***" not in result

    def test_case_insensitive_redaction(self, monitor):
        content = "API_KEY = 'testsecret123'"
        result = monitor._sanitize_content(content)
        assert "testsecret123" not in result
        assert "API_KEY=***REDACTED***" in result


@pytest.mark.parametrize("prefix,body", [
    ("xapp-1-A0B1C2D3E4-", "f0" * 32), ("sbp_", "a1" * 20), ("sb_secret_", "aB3" * 10), ("lin_api_", "aB3" * 13),
    ("ntn_", "aB3" * 15), ("r8_", "aB3" * 12), ("tvly-", "aB3" * 10), ("nfp_", "aB3" * 13), ("figd_", "aB3" * 13),
    ("PMAK-", "a1" * 12 + "-" + "b2" * 17), ("ATATT3", "aB3" * 40), ("sq0atp-", "aB3" * 7), ("dp.pt.", "aB3" * 14),
    ("dapi", "a1" * 16), ("SK", "a1" * 16), ("key-", "a1" * 16), ("MTA", "aB3" * 8 + ".aB3xY1." + "aB3" * 12),
])
def test_provider_keys_pasted_alone_are_removed(prefix, body):
    from memory import redact

    assert body[:12] not in redact.redact_text(f"here it is {prefix}{body} ok")


@pytest.mark.parametrize("text", ["use password Xk29fjQ71 to log in", "ALTER USER a PASSWORD 'Xk29fjQ71'",
                                  "machine h login u password Xk29fjQ71"])
def test_a_password_named_without_a_separator_is_removed(text):
    from memory import redact

    assert "Xk29fjQ71" not in redact.redact_text(text)


def test_ordinary_text_about_passwords_and_keys_is_kept():
    from memory import redact

    text = "The password reset page needs a password manager, a key-value store, r8_config and SKU 1234."
    assert redact.redact_text(text) == text


if __name__ == "__main__":
    pytest.main([__file__, "-v"])