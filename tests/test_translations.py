"""Checks on translations/en.json that hassfest doesn't make."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

EN = json.loads(
    (
        Path(__file__).parents[1]
        / "custom_components/eon_next_home/translations/en.json"
    ).read_text(encoding="utf-8")
)

STEPS = [
    (flow, name, step)
    for flow in ("config", "options")
    for name, step in EN[flow]["step"].items()
]


@pytest.mark.parametrize(
    ("flow", "name", "step"), STEPS, ids=[f"{f}.{n}" for f, n, _ in STEPS]
)
def test_every_field_has_a_description(flow: str, name: str, step: dict) -> None:
    """Each form field has help text under it (quality scale rule `config-flow`)."""
    assert set(step.get("data_description", {})) == set(step.get("data", {}))
    assert all(step["data_description"].values())
