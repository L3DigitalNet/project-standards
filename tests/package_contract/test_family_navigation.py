"""Every family's landing pages lead to the version the catalog selects by default.

The version is read from the catalog. Earlier cuts pinned it in one test per retained
version, so each new cut had to edit modules about payloads it did not change.
"""

import re
import tomllib
from pathlib import Path
from typing import cast

import pytest

_ROOT = Path(__file__).resolve().parents[2]
_VERSION_LINK = re.compile(r"\bversions/(\d+(?:\.\d+)+)/([\w.-]+)")


def _defaults() -> dict[str, str]:
    catalog = tomllib.loads((_ROOT / "catalogs/5.toml").read_text(encoding="utf-8"))
    packages = cast("list[dict[str, str]]", catalog["packages"])
    return {item["id"]: item["version"] for item in packages if item["role"] == "default"}


@pytest.mark.parametrize("name", ["README.md", "adopt.md", "agent-summary.md"])
@pytest.mark.parametrize(("family", "version"), sorted(_defaults().items()))
def test_family_navigation__landing_page__links_the_default_version_only(
    family: str, version: str, name: str
) -> None:
    content = (_ROOT / "standards" / family / name).read_text(encoding="utf-8")
    links = set(_VERSION_LINK.findall(content))

    assert (version, name) in links
    assert {linked for linked, _ in links} == {version}
