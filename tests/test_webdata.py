"""The dashboard's exported model data and fixtures must match the Python model."""

from hotfire import webdata


def test_stand_json_is_current() -> None:
    assert webdata.MOTOR_JSON.read_text() == webdata.stand_json()


def test_fixture_is_current() -> None:
    wire, report = webdata.fixture()
    assert webdata.FIXTURE_BIN.read_bytes() == wire
    assert webdata.FIXTURE_REPORT.read_text() == report
