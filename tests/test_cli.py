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
