"""Configuration loading, validation, interpolation and secret resolution."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from wde.engagement.config import (
    parse_spec_dict,
    resolve_credentials_ref,
)
from wde.errors import ConfigError

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "configs" / "engagement_valid.yaml"


def _base_spec() -> dict:
    import yaml

    return yaml.safe_load(FIXTURE.read_text())


def test_load_valid_spec() -> None:
    from wde.engagement.config import load_spec_file

    spec = load_spec_file(FIXTURE)
    assert spec.engagement.name == "acceptance-test"
    assert spec.execution.profile == "lower-env"
    assert spec.execution.external_side_effects == "deny"
    assert spec.roles[0].credentials_ref == "WDE_TEST_ADMIN"
    assert spec.ai.roles["classifier"].model == "test-model"
    assert spec.ai.price_table["openai-compatible/test-model"].input_per_1k == 0.5


def test_unknown_top_level_key_rejected() -> None:
    data = _base_spec()
    data["bogus_section"] = {"x": 1}
    with pytest.raises(ConfigError, match="bogus_section"):
        parse_spec_dict(data)


def test_missing_authorization_rejected() -> None:
    data = _base_spec()
    del data["engagement"]["authorization"]
    with pytest.raises(ConfigError, match="authorization"):
        parse_spec_dict(data)


def test_invalid_profile_value_rejected() -> None:
    data = _base_spec()
    data["execution"]["profile"] = "staging"
    with pytest.raises(ConfigError, match="profile"):
        parse_spec_dict(data)


def test_expected_network_evidence_validated_at_db_layer_not_config() -> None:
    # config layer: no such field; extra=forbid on nested models
    data = _base_spec()
    data["exploration"]["made_up"] = True
    with pytest.raises(ConfigError):
        parse_spec_dict(data)


def test_env_interpolation_and_missing_var(monkeypatch) -> None:
    data = _base_spec()
    data["engagement"]["target_url"] = "http://${WDE_TEST_HOST}:59999"
    monkeypatch.setenv("WDE_TEST_HOST", "10.0.0.42")
    spec = parse_spec_dict(data)
    assert spec.engagement.target_url == "http://10.0.0.42:59999"

    monkeypatch.delenv("WDE_TEST_HOST", raising=False)
    with pytest.raises(ConfigError, match="WDE_TEST_HOST"):
        parse_spec_dict(data)


def test_credentials_ref_resolution(monkeypatch) -> None:
    monkeypatch.setenv("WDE_TEST_ADMIN", "hunter2")
    assert resolve_credentials_ref("WDE_TEST_ADMIN") == "hunter2"
    monkeypatch.delenv("WDE_TEST_ADMIN", raising=False)
    with pytest.raises(ConfigError, match="WDE_TEST_ADMIN"):
        resolve_credentials_ref("WDE_TEST_ADMIN")


def test_compiled_snapshot_never_contains_secret_values(monkeypatch) -> None:
    monkeypatch.setenv("WDE_TEST_ADMIN", "hunter2")
    from wde.engagement.config import compiled_snapshot, load_spec_file

    snapshot = compiled_snapshot(load_spec_file(FIXTURE))
    flat = str(snapshot)
    assert "hunter2" not in flat
    assert "WDE_TEST_ADMIN" in flat  # reference kept, value never stored


def test_duplicate_role_names_rejected() -> None:
    data = _base_spec()
    data["roles"].append(copy.deepcopy(data["roles"][0]))
    with pytest.raises(ConfigError, match="duplicate role names"):
        parse_spec_dict(data)
