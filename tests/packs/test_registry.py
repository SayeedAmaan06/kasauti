"""Pack discovery through the ``kasauti.packs`` entry-point group."""

from __future__ import annotations

import logging
import sys
import uuid
from importlib.metadata import EntryPoints
from pathlib import Path

import pytest

from kasauti.checks.registry import CHECKS
from kasauti.packs import registry
from kasauti.packs.registry import (
    PackNotFound,
    clear_pack_cache,
    discover_packs,
    get_pack,
    load_packs,
)
from kasauti.protocols import Pack

BUILTIN = ("agent", "classification", "extraction", "generation")


def _install_temp_package(root: Path, entries: dict[str, str], modules: dict[str, str]) -> None:
    """Write modules and a ``.dist-info`` with ``kasauti.packs`` entry points under ``root``."""
    dist = root / f"kasauti_temp_pack_{uuid.uuid4().hex[:8]}-0.1.dist-info"
    dist.mkdir(parents=True)
    (dist / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {dist.name.split('-')[0]}\nVersion: 0.1\n",
        encoding="utf-8",
        newline="\n",
    )
    lines = ["[kasauti.packs]", *(f"{name} = {target}" for name, target in entries.items())]
    (dist / "entry_points.txt").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    for module, source in modules.items():
        (root / f"{module}.py").write_text(source, encoding="utf-8", newline="\n")


DUMMY_SOURCE = """
from pathlib import Path

class DummyPack:
    name = "{name}"

    def checks(self):
        return {{}}

    def perturbations(self):
        return {{}}

    def mutators(self):
        return {{}}

    def template(self):
        return Path(__file__).parent

PACK = DummyPack()
"""


@pytest.fixture
def temp_site(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    site = tmp_path / "site"
    site.mkdir()
    monkeypatch.syspath_prepend(str(site))
    return site


def _module_name() -> str:
    return f"dummy_pack_{uuid.uuid4().hex[:8]}"


def test_load_packs_finds_every_builtin_pack() -> None:
    packs = load_packs()
    assert set(BUILTIN) <= set(packs)
    for name in BUILTIN:
        assert isinstance(packs[name], Pack)
        assert packs[name].name == name


def test_builtin_pack_checks_never_shadow_core_or_each_other() -> None:
    seen: dict[str, str] = {}
    for name in BUILTIN:
        for check in get_pack(name).checks():
            assert check not in CHECKS, f"{name}.{check} shadows a core check"
            assert check not in seen, f"{check} defined by {seen.get(check)} and {name}"
            seen[check] = name


def test_get_pack_returns_the_pack() -> None:
    assert get_pack("extraction").name == "extraction"


def test_get_pack_unknown_name_suggests_the_nearest() -> None:
    with pytest.raises(PackNotFound, match="did you mean 'extraction'"):
        get_pack("extracton")


def test_get_pack_unknown_name_lists_known_packs_when_nothing_is_close() -> None:
    with pytest.raises(PackNotFound, match=r"known packs: .*agent"):
        get_pack("zzzzzzzzzz")


def test_dummy_pack_from_temp_package_loads_through_entry_point(temp_site: Path) -> None:
    module = _module_name()
    _install_temp_package(
        temp_site,
        {"dummy": f"{module}:PACK"},
        {module: DUMMY_SOURCE.format(name="dummy")},
    )
    try:
        packs = load_packs()
        assert "dummy" in packs
        assert isinstance(packs["dummy"], Pack)
        assert get_pack("dummy").template() == temp_site
        assert set(BUILTIN) <= set(packs)
    finally:
        sys.modules.pop(module, None)


def test_broken_pack_is_reported_by_name_and_others_still_load(
    temp_site: Path, caplog: pytest.LogCaptureFixture
) -> None:
    module = _module_name()
    _install_temp_package(
        temp_site,
        {"broken": f"{module}:PACK", "missing": "no_such_module_xyz:PACK"},
        {module: "raise RuntimeError('boom')\n"},
    )
    try:
        with caplog.at_level(logging.WARNING, logger="kasauti.packs"):
            packs, failures = discover_packs()
        assert set(failures) == {"broken", "missing"}
        assert "RuntimeError" in failures["broken"]
        assert set(BUILTIN) <= set(packs)
        assert "broken" in caplog.text
        assert load_packs().keys() >= set(BUILTIN)
        with pytest.raises(PackNotFound, match="'broken' failed to load: RuntimeError"):
            get_pack("broken")
    finally:
        sys.modules.pop(module, None)


def test_kasauti_name_that_fails_is_not_replaced_by_a_stray_package(temp_site: Path) -> None:
    module = _module_name()
    _install_temp_package(
        temp_site,
        {"ghost": "kasauti.no_such_pack_xyz:PACK"},
        {module: DUMMY_SOURCE.format(name="ghost")},
    )
    _install_temp_package(temp_site, {"ghost": f"{module}:PACK"}, {})
    try:
        packs, failures = discover_packs()
        assert "ghost" not in packs
        assert failures["ghost"].startswith("failed to load")
    finally:
        sys.modules.pop(module, None)


def test_object_that_is_not_a_pack_is_reported(temp_site: Path) -> None:
    module = _module_name()
    _install_temp_package(temp_site, {"notapack": f"{module}:PACK"}, {module: "PACK = 3\n"})
    try:
        packs, failures = discover_packs()
        assert "notapack" not in packs
        assert "does not implement Pack" in failures["notapack"]
    finally:
        sys.modules.pop(module, None)


def test_pack_whose_name_differs_from_its_entry_point_is_reported(temp_site: Path) -> None:
    module = _module_name()
    _install_temp_package(
        temp_site, {"alias": f"{module}:PACK"}, {module: DUMMY_SOURCE.format(name="other")}
    )
    try:
        packs, failures = discover_packs()
        assert "alias" not in packs
        assert "'other'" in failures["alias"]
    finally:
        sys.modules.pop(module, None)


def test_discovery_is_cached_for_the_process(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    real = registry.entry_points

    def counting(**kwargs: str) -> EntryPoints:
        calls.append(kwargs["group"])
        return real(**kwargs)

    monkeypatch.setattr(registry, "entry_points", counting)
    get_pack("extraction")
    get_pack("agent")
    load_packs()
    discover_packs()
    assert calls == [registry.ENTRY_POINT_GROUP]


def test_clear_pack_cache_finds_a_pack_installed_later(temp_site: Path) -> None:
    assert "late" not in load_packs()
    module = _module_name()
    _install_temp_package(
        temp_site, {"late": f"{module}:PACK"}, {module: DUMMY_SOURCE.format(name="late")}
    )
    try:
        assert "late" not in load_packs()
        clear_pack_cache()
        assert get_pack("late").name == "late"
    finally:
        sys.modules.pop(module, None)


def test_callers_cannot_change_the_cached_discovery() -> None:
    packs, failures = discover_packs()
    packs.clear()
    failures["x"] = "y"
    load_packs().clear()
    again, again_failures = discover_packs()
    assert set(BUILTIN) <= set(again)
    assert "x" not in again_failures


def test_duplicate_of_a_builtin_name_keeps_the_builtin(temp_site: Path) -> None:
    from kasauti.packs.extraction.pack import PACK as BUILTIN_EXTRACTION

    module = _module_name()
    _install_temp_package(
        temp_site,
        {"extraction": f"{module}:PACK"},
        {module: DUMMY_SOURCE.format(name="extraction")},
    )
    try:
        packs, failures = discover_packs()
        assert packs["extraction"] is BUILTIN_EXTRACTION
        assert "more than once" in failures["extraction"]
        assert module in failures["extraction"]
        assert get_pack("extraction") is BUILTIN_EXTRACTION
    finally:
        sys.modules.pop(module, None)
