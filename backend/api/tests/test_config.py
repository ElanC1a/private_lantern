"""api/config.py: one rule for every switch, and the comparison's options from them."""

import dataclasses

import pytest

from api import config
from changes.options import CompareOptions


@pytest.mark.parametrize("value, on", [(None, True), ("", True), ("1", True), ("yes", True), ("0", False), ("false", False),
                                       (" Off ", False), ("NO", False)])
def test_a_switch_is_on_unless_set_off(monkeypatch, value, on):
    if value is None:
        monkeypatch.delenv("SOME_SWITCH", raising=False)
    else:
        monkeypatch.setenv("SOME_SWITCH", value)
    assert config.flag("SOME_SWITCH") is on


def test_compare_options_follow_their_switches(monkeypatch):
    assert set(config.COMPARE_SWITCHES) == {f.name for f in dataclasses.fields(CompareOptions)}  # every option has one
    for name in config.COMPARE_SWITCHES.values():
        monkeypatch.delenv(name, raising=False)
    assert config.compare_options() == CompareOptions()
    monkeypatch.setenv("CHANGES_FLOOR_PLANE", "0")
    assert config.compare_options() == CompareOptions(floor_plane=False)
