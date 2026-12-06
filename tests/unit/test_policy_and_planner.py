"""PolicyGate, risk suggestion, CRUD classification, deterministic planner (§9, F2)."""

from __future__ import annotations

from wde.exploration.classify import (
    CRUD_CREATE,
    CRUD_DELETE,
    CRUD_OTHER,
    CRUD_READ,
    CRUD_SEARCH,
    CRUD_UPDATE,
    classify_action,
    classify_exchange,
    classify_label,
)
from wde.exploration.planner import (
    DeterministicPlanner,
    assign_op,
    expected_evidence_for,
    is_hover_candidate,
)
from wde.exploration.policy import (
    RISK_DESTRUCTIVE,
    RISK_READONLY,
    RISK_REVERSIBLE,
    PolicyGate,
    suggest_risk_category,
)


def _obs(**overrides) -> dict:
    base = {"tag": "button", "type": "button", "role": "", "ariaLabel": "", "text": "",
            "value": "", "nameAttr": "", "ancestorContext": []}
    base.update(overrides)
    return base


def _gate(**overrides) -> PolicyGate:
    values = dict(execution_profile="prod", external_side_effects="deny",
                  allowed_operations=[], denied_url_patterns=[],
                  scope_include=["https://app.example/*"], scope_exclude=[])
    values.update(overrides)
    return PolicyGate(**values)


# -- risk suggestion ----------------------------------------------------------


def test_risk_suggestion_categories() -> None:
    assert suggest_risk_category("click", _obs(text="Delete record")) == RISK_DESTRUCTIVE
    assert suggest_risk_category("click", _obs(text="Approve leave")) == RISK_DESTRUCTIVE
    assert suggest_risk_category("click", _obs(text="Save changes")) == RISK_REVERSIBLE
    assert suggest_risk_category("click", _obs(text="View details")) == RISK_READONLY
    assert suggest_risk_category("hover", _obs(text="Whatever")) == RISK_READONLY
    assert suggest_risk_category("click", _obs(text="Mystery button")) == "unknown"


# -- the gate -------------------------------------------------------------------


def test_lower_env_executes_destructive_operations() -> None:
    gate = _gate(execution_profile="lower-env")
    decision = gate.authorize("click", _obs(text="Delete record"))
    assert decision.allowed and decision.risk_category == RISK_DESTRUCTIVE


def test_prod_default_denies_destructive_and_reversible() -> None:
    gate = _gate()
    assert not gate.authorize("click", _obs(text="Delete record")).allowed
    assert not gate.authorize("click", _obs(text="Save changes")).allowed
    assert gate.authorize("click", _obs(text="View details")).allowed


def test_prod_explicit_allowlist_authorizes() -> None:
    gate = _gate(allowed_operations=["edit"])
    assert gate.authorize("click", _obs(text="Save changes")).allowed
    assert not gate.authorize("click", _obs(text="Delete record")).allowed
    gate = _gate(allowed_operations=["edit", "delete"])
    assert gate.authorize("click", _obs(text="Delete record")).allowed


def test_external_side_effects_denied_regardless_of_profile() -> None:
    gate = _gate(execution_profile="lower-env")
    decision = gate.authorize("click", _obs(text="Send notification"))
    assert not decision.allowed and "external side effects" in decision.reason
    gate = _gate(execution_profile="lower-env", external_side_effects="allow")
    assert gate.authorize("click", _obs(text="Send notification")).allowed


def test_scope_and_denied_patterns() -> None:
    gate = _gate(scope_include=["https://app.example/*"])
    assert gate.url_in_scope("https://app.example/x")
    assert not gate.url_in_scope("https://other.example/x")
    gate = _gate(denied_url_patterns=["*/payments/*"])
    decision = gate.authorize("click", _obs(text="View"), "https://app.example/payments/1")
    assert not decision.allowed and "denied by pattern" in decision.reason


def test_unknown_risk_treated_conservatively_in_prod() -> None:
    gate = _gate()
    assert not gate.authorize("click", _obs(text="Mystery button")).allowed


# -- CRUD classification (F2: behaviour first, labels second) --------------------


def test_classification_from_observed_exchange() -> None:
    assert classify_exchange("DELETE", "/api/resources/1") == CRUD_DELETE
    assert classify_exchange("POST", "/api/resources") == CRUD_CREATE
    assert classify_exchange("POST", "/api/resources/create") == CRUD_CREATE
    assert classify_exchange("PUT", "/api/resources/1") == CRUD_UPDATE
    assert classify_exchange("GET", "/api/resources/search?q=x") == CRUD_SEARCH
    assert classify_exchange("GET", "/api/resources") == CRUD_READ


def test_classification_label_fallback() -> None:
    assert classify_label("Delete record") == CRUD_DELETE
    assert classify_label("Edit profile") == CRUD_UPDATE
    assert classify_label("Create resource") == CRUD_CREATE
    assert classify_label("Search records") == CRUD_SEARCH
    assert classify_label("Mystery") == CRUD_OTHER


def test_network_evidence_wins_over_label() -> None:
    # a "Delete"-labelled button that actually issued a GET is read, not delete
    kind, evidence = classify_action("GET", "/api/resources", "Delete record")
    assert kind == CRUD_READ and evidence == "network"
    kind, evidence = classify_action(None, None, "Delete record")
    assert kind == CRUD_DELETE and evidence == "label"
    assert classify_action(None, None, "x") == (CRUD_OTHER, "label")


# -- deterministic planner (Module E fast path) -----------------------------------


def test_op_assignment() -> None:
    assert assign_op(_obs(tag="select")) == "select"
    assert assign_op(_obs(tag="input", type="text")) == "fill"
    assert assign_op(_obs(tag="input", type="file")) == "upload"  # §6.2 metadata (Phase 5)
    assert assign_op(_obs(tag="button")) == "click"
    assert assign_op(_obs(tag="div", role="button")) == "click"
    assert assign_op(_obs(tag="div", dropzone="true")) == "dropzone"  # F9
    assert assign_op(_obs(tag="li", in_sortable="true")) == "drag"  # F9


def test_expected_network_evidence_dispositions() -> None:
    assert expected_evidence_for("hover", _obs()) == "none"
    assert expected_evidence_for("click", _obs(text="Submit Request")) == "required"
    assert expected_evidence_for("click", _obs(text="Open panel")) == "unknown"
    assert expected_evidence_for("fill", _obs()) == "unknown"


def test_planner_produces_actionable_plans() -> None:
    planner = DeterministicPlanner(test_data_prefix="wt-")
    plan = planner.plan(_obs(tag="input", type="text", nameAttr="request_name"))
    assert plan.op == "fill" and plan.input_value.startswith("wt-")
    assert plan.target["name_attr"] == "request_name"

    plan = planner.plan(_obs(tag="select"))
    assert plan.explore_dropdown

    plan = planner.plan(_obs(text="Delete record"))
    assert plan.risk_category == RISK_DESTRUCTIVE
    assert plan.expected_network_evidence in {"required", "unknown"}


def test_hover_candidates_bounded_to_navigation_surfaces() -> None:
    nav_obs = _obs(tag="a", text="Admin", ancestorContext=[{"tag": "nav", "role": "", "ariaLabel": "", "rowId": ""}])
    plain_obs = _obs(tag="button", text="Plain", ancestorContext=[])
    assert is_hover_candidate(nav_obs)
    assert not is_hover_candidate(plain_obs)


def test_reversible_risk_constant_shape() -> None:
    assert {RISK_READONLY, RISK_REVERSIBLE, RISK_DESTRUCTIVE} == {"1", "2", "3"}
