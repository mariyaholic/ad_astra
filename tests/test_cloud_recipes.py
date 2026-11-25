from pathlib import Path

import pytest
import yaml

from cygnus import cloud, cloud_scout


RECIPE_DIR = Path(__file__).resolve().parents[1] / "cloud"


def load_recipe(name):
    return yaml.safe_load((RECIPE_DIR / name).read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("name", "normalize"),
    [
        ("workflow.yaml", cloud.normalize_config),
        ("autopilot.yaml", cloud.normalize_config),
        ("t3_followup.yaml", cloud.normalize_config),
        ("t3_prf.yaml", cloud.normalize_config),
        ("blind_transit.yaml", cloud.normalize_config),
        ("gaia_nss.yaml", cloud.normalize_config),
        ("scout.yaml", cloud_scout.normalize_config),
        ("scout_pilot.yaml", cloud_scout.normalize_config),
        ("scout_gaia.yaml", cloud_scout.normalize_config),
    ],
)
def test_cloud_recipe_normalizes(name, normalize):
    normalize(load_recipe(name))


def test_t3_prf_recipe_is_scoped():
    recipe = cloud.normalize_config(load_recipe("t3_prf.yaml"))
    assert recipe["t3_prf_resolution"] is True
    assert recipe["t3"]["tests"] == ["prf_source_fit"]


@pytest.mark.parametrize("name", ["autopilot.yaml", "t3_followup.yaml"])
def test_t3_followup_recipes_build_packets_and_check_independent_sky(name):
    recipe = cloud.normalize_config(load_recipe(name))
    assert recipe["t3"]["auto_build"] is True
    assert "independent_sky" in recipe["t3"]["tests"]


def test_scout_pilot_recipe_is_bounded():
    recipe = cloud_scout.normalize_config(load_recipe("scout_pilot.yaml"))
    assert recipe["target_limit"] == 1
    assert recipe["field_limit"] == 1
    assert recipe["max_jobs"] <= 25
