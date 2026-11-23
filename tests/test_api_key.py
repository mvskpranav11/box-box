from unittest.mock import MagicMock

import anthropic
import httpx2
import pytest

import api_key
from api_key import KeySource, KeyStatus, get_api_key, load_saved_key, save_key, delete_key, validate_key

REQ = httpx2.Request("GET", "https://api.anthropic.com/v1/models")


def factory_raising(exc):
    client = MagicMock()
    client.models.list.side_effect = exc
    return MagicMock(return_value=client)


def status_error(cls, code):
    return cls("err", response=httpx2.Response(code, request=REQ), body=None)


def test_valid_key():
    factory = factory_raising(None)
    factory.return_value.models.list.side_effect = None
    result = validate_key("sk-ant-good", client_factory=factory)
    assert result.ok
    factory.return_value.models.list.assert_called_once_with(limit=1)
    assert factory.call_args.kwargs["api_key"] == "sk-ant-good"


def test_empty_key_rejected_without_call():
    factory = MagicMock()
    assert validate_key("   ", client_factory=factory).status is KeyStatus.INVALID
    factory.assert_not_called()


def test_invalid_key_401():
    result = validate_key("sk-ant-bad", client_factory=factory_raising(status_error(anthropic.AuthenticationError, 401)))
    assert result.status is KeyStatus.INVALID


def test_forbidden_403_is_invalid():
    result = validate_key("k", client_factory=factory_raising(status_error(anthropic.PermissionDeniedError, 403)))
    assert result.status is KeyStatus.INVALID


def test_network_error():
    result = validate_key("k", client_factory=factory_raising(anthropic.APIConnectionError(request=REQ)))
    assert result.status is KeyStatus.NETWORK_ERROR


def test_server_error():
    result = validate_key("k", client_factory=factory_raising(status_error(anthropic.InternalServerError, 500)))
    assert result.status is KeyStatus.OTHER_ERROR
    assert "500" in result.message


def test_result_message_never_contains_key():
    key = "sk-ant-secret123"
    for exc in (status_error(anthropic.AuthenticationError, 401), anthropic.APIConnectionError(request=REQ)):
        assert key not in validate_key(key, client_factory=factory_raising(exc)).message


def test_keychain_round_trip(fake_keyring):
    assert load_saved_key() is None
    save_key("  sk-ant-x  ")
    assert load_saved_key() == "sk-ant-x"
    delete_key()
    assert load_saved_key() is None
    delete_key()  # absent: no error


def test_keychain_preferred_over_env(fake_keyring, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-env")
    assert get_api_key() == ("sk-ant-env", KeySource.ENV)
    save_key("sk-ant-chain")
    assert get_api_key() == ("sk-ant-chain", KeySource.KEYCHAIN)


def test_no_key(fake_keyring, monkeypatch):
    monkeypatch.setattr(api_key, "env_fallback_key", lambda: None)
    assert get_api_key() is None
