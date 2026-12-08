from copy import deepcopy

import pytest

from scripts.verify_runtime_sbom import validate_bom


@pytest.fixture
def inventory():
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "metadata": {"component": {"bom-ref": "root"}},
        "components": [{"bom-ref": "example", "name": "example", "version": "1.0.0",
                        "purl": "pkg:pypi/example@1.0.0", "externalReferences": [
                            {"type": "distribution", "url": "https://files.pythonhosted.org/example.whl"}
                        ]}],
        "dependencies": [{"ref": "root", "dependsOn": ["example"]}, {"ref": "example"}],
    }


def test_inventory_preserves_graph_and_ecosystem(inventory):
    assert validate_bom(inventory, "pypi") == {"ecosystem": "pypi", "components": 1, "graph_nodes": 2}
    with pytest.raises(ValueError, match="matching purl"):
        validate_bom(inventory, "npm")


@pytest.mark.parametrize("url", [
    "https://user:pass@files.pythonhosted.org/file.whl",
    "https://files.pythonhosted.org/file.whl?temporary-key=example",
    "https://private.invalid/file.whl",
])
def test_nonpublic_distribution_refs_fail_before_artifact(inventory, url):
    inventory["components"][0]["externalReferences"][0]["url"] = url
    with pytest.raises(ValueError, match="uncredentialed public registry"):
        validate_bom(inventory, "pypi")


def test_incomplete_or_ambiguous_graph_is_rejected(inventory):
    missing = deepcopy(inventory)
    missing["dependencies"].pop()
    with pytest.raises(ValueError, match="exactly once"):
        validate_bom(missing, "pypi")
    inventory["dependencies"][0]["dependsOn"].append("undeclared")
    with pytest.raises(ValueError, match="undeclared component"):
        validate_bom(inventory, "pypi")
