from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from partsmith.contract import MAX_PARAMS, MAX_SCRIPT, read_specs, resolve
from partsmith.errors import ContractError, ParamError
from partsmith.wire import WireError, pack, unpack

BUILD = "\ndef build(p):\n    return None\n"


def test_reads_the_controls_without_running_the_script() -> None:
    script = "raise SystemExit\nPARAMS = {'a': {'value': 2, 'min': 1, 'max': 3}}" + BUILD
    assert read_specs(script)["a"].max == 3


@pytest.mark.parametrize(
    ("script", "message"),
    [
        ("PARAMS = {", "^line 1: the script is not valid Python: .*never closed"),
        ("a\0", "^the script is not valid Python: .*null"),
        ("PARAMS = {}", "^the script has no build"),
        ("def build(p):\n    pass", "^the script has no PARAMS dictionary$"),
        ("PARAMS = {}\ndef build():\n    pass", "exactly one argument"),
        ("PARAMS = {}\ndef expect(a, b):\n    pass" + BUILD, "expect takes"),
        ("PARAMS = dict(a=1)" + BUILD, "^PARAMS must be a plain literal"),
        ("PARAMS = [1]" + BUILD, "^PARAMS must be a dictionary$"),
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
    ("values", "message"),
    [
        ({"depth": 1, "a": 2}, "unknown parameter a, depth; this part has: width, teeth, lid"),
        ({"width": 20.01}, "width = 20.01 mm is outside 5..20 mm"),
        ({"width": 4.99}, "width = 4.99 mm is outside 5..20 mm"),
        ({"width": float("nan")}, "width is a number"),
        ({"teeth": True}, "teeth is a number"),
        ({"teeth": 2.5}, "teeth is a whole number"),
        ({"lid": 1}, "lid is yes or no"),
    ],
)
def test_rejects_values_out_of_range_or_of_another_kind(
    values: dict[str, float], message: str
) -> None:
    with pytest.raises(ParamError) as caught:
        resolve(SPECS, values)
    assert str(caught.value) == message


def test_the_ends_of_a_range_are_inside() -> None:
    assert resolve(SPECS, {"width": 5})["width"] == 5
    assert resolve(SPECS, {"width": 20})["width"] == 20


def test_a_part_without_controls_says_so() -> None:
    with pytest.raises(ParamError, match=r"this part has: none$"):
        resolve({}, {"a": 1})


def test_the_limits_are_inclusive_and_a_type_hint_is_allowed() -> None:
    forty = ", ".join(f"'a{i}': {{'value': True}}" for i in range(MAX_PARAMS))
    script = f"OTHER: int\nPARAMS: dict = {{{forty}}}" + BUILD
    assert len(read_specs(script.ljust(MAX_SCRIPT, "\n"))) == MAX_PARAMS


def test_the_message_points_at_the_field() -> None:
    bad = "PARAMS = {'a': {'value': 1, 'min': 0, 'max': 2, 'x': 1}}" + BUILD
    with pytest.raises(ContractError, match=r"^PARAMS\['a'\]: x: "):
        read_specs(bad)
    with pytest.raises(ContractError, match=r"^PARAMS\['a'\]: Value error, "):
        read_specs("PARAMS = {'a': {'value': 1}}" + BUILD)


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
