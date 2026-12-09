"""Command line smoke tests."""

from pathlib import Path

import pytest

from hotfire.cli import main


def test_motor(capsys) -> None:  # type: ignore[no-untyped-def]
    assert main(["motor"]) == 0
    out = capsys.readouterr().out
    assert "Peak pressure" in out and "MPa" in out


def test_sim_decode_analyze(tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    cap = tmp_path / "run.bin"
    assert main(["sim", "-o", str(cap), "--seed", "3"]) == 0
    assert "Designation" in capsys.readouterr().out
    assert main(["decode", str(cap)]) == 0
    assert (tmp_path / "run.csv").exists()
    assert main(["analyze", str(tmp_path / "run.csv"), "--prop-mass", "153"]) == 0
    out = capsys.readouterr().out
    assert "Specific impulse" in out and "H1" in out


def test_missing_file_is_a_clean_error(capsys) -> None:  # type: ignore[no-untyped-def]
    assert main(["analyze", "does-not-exist.bin"]) == 2
    assert "error" in capsys.readouterr().err


def test_record_sim_writes_session(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["record", "--sim", "--speed", "0", "--out", str(tmp_path), "--name", "ci"]) == 0
    out = capsys.readouterr().out
    assert "H127" in out and "saved" in out
    (folder,) = tmp_path.iterdir()
    assert folder.name.endswith("_ci")
    assert {p.name for p in folder.iterdir()} == {"raw.bin", "data.csv", "session.json"}
