import json
import sys
from unittest.mock import Mock

import httpx
import pytest
from packaging.version import Version

from kitani import cli, updates
from kitani.profile import Profile


def wheel(v, **metadata):
    return {"filename": f"kitani_cli-{v}-py3-none-any.whl", **metadata}


def test_latest_stable_for_this_python():
    files = [
        wheel("0.9"),
        wheel("0.10"),
        wheel("1.0rc1"),
        wheel("2.0", yanked="withdrawn"),
        wheel("2.1", yanked=""),
        wheel("3", **{"requires-python": ">=99"}),
        {"filename": "another-8.tar.gz"},
    ]
    assert updates.latest_release(files) == Version("0.10")


def interactive(monkeypatch):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True)


@pytest.fixture
def terminal(tmp_path, monkeypatch):
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("KITANI_NO_UPDATE_CHECK", raising=False)
    monkeypatch.setattr(updates, "version", lambda _: "0.2.0")
    return Profile(tmp_path / "profile")


@pytest.mark.parametrize(
    ("remote", "warn"), [("0.10.0", True), ("0.2", False), ("0.1", False)]
)
def test_cached_comparison_and_output(terminal, monkeypatch, capsys, remote, warn):
    interactive(monkeypatch)
    response = httpx.Response(
        200,
        json={"files": [wheel(remote)]},
        request=httpx.Request("GET", updates.INDEX),
    )
    get = Mock(return_value=response)
    monkeypatch.setattr(updates.httpx, "get", get)
    for _ in range(2):
        updates.notify_if_outdated(terminal)
        captured = capsys.readouterr()
        assert captured.out == ""
        assert ("Upgrade with:" in captured.err) == warn
    assert get.call_count == 1


def test_network_failure_is_quiet_and_cached(terminal, monkeypatch, capsys):
    interactive(monkeypatch)
    get = Mock(side_effect=httpx.ConnectError("offline"))
    monkeypatch.setattr(updates.httpx, "get", get)
    updates.notify_if_outdated(terminal)
    updates.notify_if_outdated(terminal)
    assert get.call_count == 1 and capsys.readouterr().err == ""


def test_pipx_upgrade_for_git_wallet_install(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "prefix", str(tmp_path))
    meta = tmp_path / "pipx_metadata.json"
    meta.write_text(json.dumps({"main_package": {"package_or_url": "kitani-cli"}}))
    assert updates.upgrade_command() == "pipx upgrade kitani-cli"
    meta.write_text(
        json.dumps(
            {
                "main_package": {
                    "package_or_url": "kitani-cli[wallet] @ git+https://example.org/cli.git"
                }
            }
        )
    )
    assert (
        "pipx install --force" in updates.upgrade_command()
        and "kitani-cli[wallet]" in updates.upgrade_command()
    )


def test_json_and_offline_skip_lookup(terminal, monkeypatch):
    interactive(monkeypatch)
    monkeypatch.setenv("KITANI_CONFIG_DIR", str(terminal.path.parent))
    monkeypatch.setattr(cli, "execute", lambda *_: {})
    monkeypatch.setattr(
        updates.httpx, "get", lambda *a, **kw: pytest.fail("unexpected PyPI check")
    )
    assert cli.main(["doctor", "--offline"]) == 0
    assert cli.main(["models", "--json"]) == 0
    monkeypatch.setenv("KITANI_NO_UPDATE_CHECK", "1")
    assert cli.main(["models"]) == 0
