"""The example scenarios the dashboard's New scenario form can start from (5.5.2).

They come from two places already in the repo:

- the documented example files in data/examples/valid/ (Epic 2), in file name order;
- the scenarios in the AI planner's approved template catalog, data/ai/approved-templates.json
  (Epic 3), in the catalog's order, read with the catalog's own loader.

Each one is checked with the shared validator first, so the form is never offered a scenario that
saving would refuse. One that can't be read or doesn't pass is left out, and the server log says why.
Everything is read on each call, so an example added to the folder or the catalog shows at once.
"""

import json
import logging
from collections.abc import Iterator
from typing import Any

from ocmer.api.schemas.saved_scenarios import ExampleScenario
from ocmer.api.schemas.scenarios import Scenario
from ocmer.config import settings
from ocmer.services.scenario_generation import load_template_catalog
from ocmer.services.scenario_validation import ScenarioValidationError, validate_scenario

logger = logging.getLogger("uvicorn.error")

# The example files, relative to the data folder.
EXAMPLES_FOLDER = ("examples", "valid")


def list_example_scenarios() -> list[ExampleScenario]:
    """Every example that passes the scenario check: the example files first, then the AI catalog's."""
    return [*_example_files(), *_catalog_scenarios()]


def _example_files() -> Iterator[ExampleScenario]:
    folder = settings.data_dir.joinpath(*EXAMPLES_FOLDER)
    if not folder.is_dir():
        logger.warning("No example scenario files: %s isn't there", folder)
        return
    for path in sorted(folder.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            logger.warning("Example scenario %s left out: it can't be read (%s)", path.name, error)
            continue
        scenario = _checked(data, path.name)
        if scenario is not None:
            yield ExampleScenario(example_id=path.stem, source="example_file", scenario=scenario)


def _catalog_scenarios() -> Iterator[ExampleScenario]:
    try:
        catalog = load_template_catalog()
    except (OSError, ValueError) as error:
        logger.warning("The AI catalog's scenarios left out of the examples: it can't be read (%s)", error)
        return
    templates = catalog.get("templates") if isinstance(catalog, dict) else None
    if not isinstance(templates, list):
        logger.warning("The AI catalog's scenarios left out of the examples: it has no list of templates")
        return
    for template in templates:
        template_id = template.get("template_id") if isinstance(template, dict) else None
        if not isinstance(template_id, str) or not template_id.strip():
            logger.warning("An AI catalog template without a template_id left out of the examples")
            continue
        scenario = _checked(template.get("scenario"), f"AI template {template_id}")
        if scenario is not None:
            yield ExampleScenario(example_id=template_id, source="ai_template", scenario=scenario)


def _checked(data: Any, name: str) -> Scenario | None:
    """The example as a valid scenario, or None (and a log line) when saving would refuse it."""
    # Only a JSON object goes to the validator: it reads text as raw AI planner output.
    if not isinstance(data, dict):
        logger.warning("Example scenario %s left out: it isn't a JSON object", name)
        return None
    try:
        return validate_scenario(data)
    except ScenarioValidationError as error:
        logger.warning("Example scenario %s left out: it doesn't pass the scenario check (%s)", name, error)
        return None
