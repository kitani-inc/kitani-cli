import hashlib
import json
import os
import stat
from unittest.mock import MagicMock

import pytest

from kitani import KitaniError, cli
from kitani.profile import Profile


@pytest.fixture
def profile(tmp_path, monkeypatch):
    monkeypatch.setenv("KITANI_CONFIG_DIR", str(tmp_path / "profile"))
    monkeypatch.delenv("KITANI_FINGERPRINT", raising=False)
    monkeypatch.delenv("KITANI_API_KEY", raising=False)
    return Profile()


@pytest.fixture
def client(monkeypatch):
    session = MagicMock()
    session.__enter__.return_value = session
    monkeypatch.setattr(cli, "Kitani", lambda **kwargs: session)
    return session


def test_headless_signup_resume_and_key_storage(profile, client, monkeypatch, capsys):
    client.fingerprint = None
    client.start_signup.return_value = {
        "user_code": "ABCDE-23456",
        "device_code": "private-code",
        "verification_uri_complete": "https://kitani.ai/cli/authorize?code=ABCDE-23456",
        "interval": 5,
        "expires_in": 600,
    }
    client.poll_signup.side_effect = [
        {"status": "pending"},
        {"status": "approved", "fingerprint": "private-fp", "account_id": "account-1"},
    ]
    monkeypatch.setattr(cli.time, "sleep", lambda delay: None)
    assert cli.main(["signup", "--no-browser", "--json"]) == 0
    first = capsys.readouterr().out
    assert "private-code" not in first and json.loads(first)["status"] == "pending"
    assert cli.main(["--json", "signup", "--resume"]) == 0
    approved = capsys.readouterr().out
    assert (
        "private-fp" not in approved
        and json.loads(approved)["account_id"] == "account-1"
    )
    assert profile.get("fingerprint") == "private-fp" and profile.get("pending") is None
    if os.name == "posix":
        assert stat.S_IMODE(profile.path.stat().st_mode) == 0o600
    client.fingerprint = "private-fp"
    client.create_key.return_value = {
        "api_key": "secret-inference",
        "api_key_record": {"name": "CLI", "id": "abc"},
    }
    assert cli.main(["keys", "create", "--name", "CLI", "--json"]) == 0
    assert "secret-inference" not in capsys.readouterr().out
    assert profile.get("api_key") == "secret-inference"


def test_env_fingerprint_cannot_mix_with_another_accounts_key(
    profile, monkeypatch, capsys
):
    profile.update(
        fingerprint="original",
        api_key="old-key",
        key_owner=hashlib.sha256(b"original").hexdigest(),
    )
    monkeypatch.setenv("KITANI_FINGERPRINT", "different")
    assert cli.main(["chat", "--model", "m", "test", "--json"]) == 3
    assert json.loads(capsys.readouterr().err)["http_status"] == 401


def test_payment_timeout_is_resumable(profile, client, capsys):
    client.payment.return_value = {"status": "submitted"}
    assert (
        cli.main(["fund", "status", "pay_abcd", "--wait", "--timeout", "0", "--json"])
        == 6
    )
    assert "pay_abcd" in json.loads(capsys.readouterr().err)["error"]
    client.submit.assert_not_called()


def test_link_key_survives_transport_error(profile, client, capsys):
    client.payment_link.side_effect = KitaniError("Connection failed")
    assert (
        cli.main(
            [
                "fund",
                "link",
                "--usd",
                "15",
                "--via",
                "sn132",
                "--idempotency-key",
                "topup-0000000001",
                "--json",
            ]
        )
        == 1
    )
    assert "topup-0000000001" in capsys.readouterr().err
    client.payment_link.assert_called_once_with(
        "15", "alpha", idempotency_key="topup-0000000001"
    )


def test_file_chat_preserves_tools_and_structured_response(
    profile, client, monkeypatch, capsys
):
    import io

    payload = {
        "model": "org/test",
        "messages": [{"role": "user", "content": "Get the time."}],
        "tools": [
            {
                "type": "function",
                "function": {"name": "clock", "parameters": {"type": "object"}},
            }
        ],
        "temperature": 0,
        "tool_choice": "auto",
    }
    reply = {
        "choices": [{"message": {"content": None, "tool_calls": [{"id": "clock-1"}]}}]
    }
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO(json.dumps(payload)))
    client.chat.return_value = reply
    assert cli.main(["chat", "--request-file", "-"]) == 0
    assert json.loads(capsys.readouterr().out) == reply
    client.chat.assert_called_once_with(
        payload["model"],
        payload["messages"],
        tools=payload["tools"],
        temperature=0,
        tool_choice="auto",
    )
    monkeypatch.setattr(
        cli.sys, "stdin", io.StringIO(json.dumps({**payload, "stream": True}))
    )
    client.stream_chat.return_value = [reply, {"usage": {"total_tokens": 23}}]
    assert cli.main(["chat", "--request-file", "-"]) == 0
    assert [
        json.loads(line) for line in capsys.readouterr().out.splitlines()
    ] == client.stream_chat.return_value


def test_request_file_conflicting_model_is_a_local_error(tmp_path, profile, client):
    f = tmp_path / "payload.json"
    f.write_text('{"model":"org/test","messages":[{"role":"user","content":"hello"}]}')
    assert cli.main(["chat", "--request-file", str(f), "--model", "other/model"]) == 1
    client.chat.assert_not_called()


def test_latest_payment_waits_for_same_invoice(profile, client, monkeypatch, capsys):
    client.payment_history.return_value = {"items": [{"id": "dashboard-123"}]}
    client.payment.side_effect = [{"status": "pending"}, {"status": "paid"}]
    monkeypatch.setattr(cli.time, "sleep", lambda n: None)
    assert cli.main(["fund", "status", "--last", "--wait", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "paid"
    client.payment_history.assert_called_once_with(limit=1)
    assert [call.args for call in client.payment.call_args_list] == [
        ("dashboard-123",)
    ] * 2


def test_recovery_code_bound_to_terminal(profile, client, monkeypatch, capsys):
    import io

    client.fingerprint = "runner-1"
    client.add_recovery_email.return_value = {
        "challenge_token": "private-challenge",
        "expires_in": 600,
    }
    assert cli.main(["recovery", "add", "runner@example.test", "--json"]) == 0
    assert "private-challenge" not in capsys.readouterr().out
    client.fingerprint = "runner-2"
    assert cli.main(["recovery", "verify", "--stdin"]) == 1
    client.verify_recovery_email.assert_not_called()
    client.fingerprint = "runner-1"
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO("012345\n"))
    client.verify_recovery_email.return_value = {"verified": True}
    assert cli.main(["recovery", "verify", "--stdin"]) == 0
    client.verify_recovery_email.assert_called_once_with("private-challenge", "012345")
    assert profile.get("recovery_pending") is None


def test_doctor_offline_redacts_credentials(profile, monkeypatch, capsys):
    monkeypatch.setenv("KITANI_API_KEY", "dummy-secret-from-environment")
    assert cli.main(["doctor", "--offline", "--json"]) == 0
    result = capsys.readouterr().out
    assert "dummy-secret" not in result
    assert json.loads(result)["api_key_source"] == "environment"
    assert json.loads(result)["account_checked"] is False


def test_doctor_still_reports_executable_with_revoked_credential(
    profile, client, capsys
):
    client.fingerprint = "revoked-token"
    client.api_key = None
    client.account.side_effect = KitaniError("Invalid fingerprint", status=401)
    assert cli.main(["doctor", "--json"]) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["invoked"] and report["account_error"]["http_status"] == 401
    assert "revoked-token" not in json.dumps(report)


def test_key_rotation_updates_saved_secret_only_after_success(profile, client, capsys):
    profile.update(api_key="original", key_id="apikey_cli_test")
    client.fingerprint = "owner"
    client.rotate_key.side_effect = KitaniError("Stale fingerprint", status=409)
    argv = [
        "keys",
        "rotate",
        "apikey_cli_test",
        "--current-fingerprint",
        "visible-hint",
        "--json",
    ]
    assert cli.main(argv) == 1
    assert profile.get("api_key") == "original"
    client.rotate_key.side_effect = None
    client.rotate_key.return_value = {
        "api_key": "replacement-secret",
        "api_key_record": {"id": "apikey_cli_test", "fingerprint": "next-hint"},
    }
    assert cli.main(argv) == 0
    assert profile.get("api_key") == "replacement-secret"
    assert "replacement-secret" not in capsys.readouterr().out
    client.rotate_key.assert_called_with("apikey_cli_test", "visible-hint")
