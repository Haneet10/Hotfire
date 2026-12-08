"""The checked-in golden vectors must match the Python reference exactly."""

from hotfire import golden


def test_frames_golden_is_current() -> None:
    assert (golden.GOLDEN_DIR / "frames.txt").read_text() == golden.render_frames()


def test_interlock_golden_is_current() -> None:
    text = (golden.GOLDEN_DIR / "interlock.txt").read_text()
    assert text == golden.render_interlock()
    # Every state is reached somewhere, so the firmware replay covers them all.
    states = {line.split()[5] for line in text.splitlines() if line[0].isdigit()}
    assert states == {"0", "1", "2", "3", "4"}
