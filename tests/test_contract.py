from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from partsmith.contract import MAX_SCRIPT, read_specs, resolve
from partsmith.errors import ContractError, ParamError
from partsmith.wire import WireError, pack, unpack

BUILD = "\ndef build(p):\n    return None\n"


def test_reads_the_controls_without_running_the_script() -> None:
    script = "raise SystemExit\nPARAMS = {'a': {'value': 2, 'min': 1, 'max': 3}}" + BUILD
    assert read_specs(script)["a"].max == 3


@pytest.mark.parametrize(
    ("script", "message"),
    [
        ("PARAMS = {", "line 1"),
        ("PARAMS = {}", "no build"),
        ("def build(p):\n    pass", "no PARAMS"),
        ("PARAMS = {}\ndef build():\n    pass", "exactly one argument"),
        ("PARAMS = {}\ndef expect(a, b):\n    pass" + BUILD, "expect takes"),
        ("PARAMS = dict(a=1)" + BUILD, "plain literal"),
        ("PARAMS = [1]" + BUILD, "must be a dictionary"),
        ("PARAMS = {'a b': {'value': 1, 'min': 0, 'max': 2}}" + BUILD, "valid parameter name"),
        ("PARAMS = {'_a': {'value': 1, 'min': 0, 'max': 2}}" + BUILD, "valid parameter name"),
        ("PARAMS = {'a': {'value': 1}}" + BUILD, "needs min and max"),
        ("PARAMS = {'a': {'value': 9, 'min': 0, 'max': 2}}" + BUILD, "outside 0..2"),
        ("PARAMS = {'a': {'value': True, 'min': 0}}" + BUILD, "no min or max"),
        ("PARAMS = {'a': {'value': 1, 'min': 0, 'max': 2, 'x': 1}}" + BUILD, "x"),
        ("#" * (MAX_SCRIPT + 1), "longer than"),
        (f"PARAMS = {{{', '.join(f'"a{i}": 1' for i in range(41))}}}" + BUILD, "more than 40"),
    ],
)
def test_says_what_is_wrong_with_the_form(script: str, message: str) -> None:
    with pytest.raises(ContractError, match=message):
        read_specs(script)


SPECS = read_specs(
    "PARAMS = {'width': {'value': 10, 'min': 5, 'max': 20},"
    "'teeth': {'value': 3, 'min': 1, 'max': 9, 'whole': True}, 'lid': {'value': False}}" + BUILD
)


def test_fills_in_the_defaults_and_keeps_the_types() -> None:
    values = resolve(SPECS, {"width": 12, "teeth": 4.0})
    assert values == {"width": 12.0, "teeth": 4, "lid": False}
    assert isinstance(values["width"], float)
    assert isinstance(values["teeth"], int)


@pytest.mark.parametrize(
    "values",
    [
        {"depth": 1},
        {"width": 20.01},
        {"width": 4.99},
        {"width": float("nan")},
        {"width": True},
        {"teeth": 2.5},
        {"lid": 1},
    ],
)
def test_rejects_values_out_of_range_or_of_another_kind(values: dict[str, float]) -> None:
    with pytest.raises(ParamError):
        resolve(SPECS, values)


@given(st.binary(max_size=200))
def test_a_forged_answer_is_an_error_and_never_a_crash(data: bytes) -> None:
    try:
        unpack(data)
    except WireError:
        return


@given(st.dictionaries(st.text(max_size=5), st.integers()), st.lists(st.binary(max_size=50)))
def test_messages_survive_the_round_trip(header: dict[str, int], blobs: list[bytes]) -> None:
    message = pack(header, blobs)
    assert unpack(message) == (header, blobs)
    with pytest.raises(WireError):
        unpack(message + b"x")
    with pytest.raises(WireError):
        unpack(message[:-1])
