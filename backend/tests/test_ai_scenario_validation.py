"""Checks for the AI scenario restrictions. No database or Ollama needed."""

from copy import deepcopy

import pytest

from ocmer.services.scenario_generation import load_template_catalog
from ocmer.services.scenario_validation import (
    InvalidCandidateError,
    validate_candidate,
)


@pytest.fixture
def catalog():
    return load_template_catalog()


@pytest.mark.parametrize("index", [0, 1])
def test_catalog_templates_pass(catalog, index):
    template = catalog["templates"][index]

    scenario = validate_candidate(
        deepcopy(template["scenario"]),
        template["template_id"],
        catalog,
    )

    assert scenario.scenario_id == template["scenario"]["scenario_id"]


def test_editable_metadata_passes(catalog):
    template = catalog["templates"][0]
    candidate = deepcopy(template["scenario"])
    candidate["scenario_id"] = "scn-custom-check"
    candidate["scenario_name"] = "Custom baseline check"
    candidate["description"] = "A generated description."

    scenario = validate_candidate(
        candidate, template["template_id"], catalog
    )

    assert scenario.scenario_id == "scn-custom-check"


@pytest.mark.parametrize(
    "change",
    [
        "unknown_target",
        "unapproved_config",
        "changed_action",
        "missing_id",
        "extra_field",
        "blank_name",
        "duplicate_test_id",
    ],
)
def test_invalid_candidates_fail(catalog, change):
    template = catalog["templates"][0]
    candidate = deepcopy(template["scenario"])

    if change == "unknown_target":
        candidate["target_template"] = "unsupported"
    elif change == "unapproved_config":
        candidate["environment_config"]["ssh_password_auth"] = "yes"
    elif change == "changed_action":
        candidate["test_cases"][0]["action"] = "An unapproved action"
    elif change == "missing_id":
        del candidate["scenario_id"]
    elif change == "extra_field":
        candidate["unexpected"] = "value"
    elif change == "blank_name":
        candidate["scenario_name"] = "   "
    elif change == "duplicate_test_id":
        candidate["test_cases"].append(
            deepcopy(candidate["test_cases"][0])
        )

    with pytest.raises(InvalidCandidateError):
        validate_candidate(candidate, template["template_id"], catalog)


def test_wrong_selected_template_fails(catalog):
    candidate = deepcopy(catalog["templates"][1]["scenario"])
    selected_id = catalog["templates"][0]["template_id"]

    with pytest.raises(InvalidCandidateError, match="fixed field"):
        validate_candidate(candidate, selected_id, catalog)


def test_unknown_template_id_fails(catalog):
    candidate = deepcopy(catalog["templates"][0]["scenario"])

    with pytest.raises(InvalidCandidateError, match="Unknown"):
        validate_candidate(candidate, "unknown-template", catalog)

def test_unknown_template_has_structured_reason(catalog):
    candidate = deepcopy(catalog["templates"][0]["scenario"])

    with pytest.raises(InvalidCandidateError) as exc_info:
        validate_candidate(candidate, "unknown-template", catalog)

    issue = exc_info.value.errors[0]
    assert issue.path == "template_id"
    assert issue.error_type == "unknown_scenario_template"
    assert "unknown-template" in issue.message


def test_missing_field_has_structured_reason(catalog):
    template = catalog["templates"][0]
    candidate = deepcopy(template["scenario"])
    del candidate["scenario_id"]

    with pytest.raises(InvalidCandidateError) as exc_info:
        validate_candidate(candidate, template["template_id"], catalog)

    assert any(
        issue.error_type == "ai_schema_required"
        and "scenario_id" in issue.message
        for issue in exc_info.value.errors
    )


def test_wrong_template_reports_all_changed_fixed_fields(catalog):
    candidate = deepcopy(catalog["templates"][1]["scenario"])
    selected_id = catalog["templates"][0]["template_id"]

    with pytest.raises(InvalidCandidateError) as exc_info:
        validate_candidate(candidate, selected_id, catalog)

    issues = exc_info.value.errors
    assert {issue.path for issue in issues} == {
        "vulnerability",
        "test_cases",
    }
    assert all(
        issue.error_type == "fixed_field_changed"
        for issue in issues
    )


def test_catalog_templates_carry_steps_and_changing_a_step_fails(catalog):
    for template in catalog["templates"]:
        scenario = validate_candidate(
            deepcopy(template["scenario"]),
            template["template_id"],
            catalog,
        )
        assert all(case.steps for case in scenario.test_cases)

    template = catalog["templates"][0]
    changed_step = deepcopy(template["scenario"])
    changed_step["test_cases"][0]["steps"][0]["command"] = "cat /etc/passwd"
    with pytest.raises(InvalidCandidateError):
        validate_candidate(changed_step, template["template_id"], catalog)
