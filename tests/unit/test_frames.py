import pytest

from renderbench.frames import FrameSpecError, parse_frames, stratified_sample


def test_parse_list_and_ranges():
    assert parse_frames("1,120,240") == [1, 120, 240]
    assert parse_frames("1-5") == [1, 2, 3, 4, 5]
    assert parse_frames(" 10-12, 3 ,11") == [3, 10, 11, 12]


def test_parse_negative_start():
    assert parse_frames("-2-1") == [-2, -1, 0, 1]


@pytest.mark.parametrize("spec", ["", " ", "a", "1,,2", "5-1", "1-x", "1-1000001"])
def test_parse_rejects(spec):
    with pytest.raises(FrameSpecError):
        parse_frames(spec)


def test_stratified_is_reproducible_and_covers_strata():
    frames = list(range(1, 451))
    a = stratified_sample(frames, 5, seed=7)
    b = stratified_sample(frames, 5, seed=7)
    assert a == b
    assert len(a) == 5
    for i, f in enumerate(a):  # one frame per stratum of 90 frames
        assert 1 + 90 * i <= f <= 90 * (i + 1)


def test_stratified_seed_changes_choice():
    frames = list(range(1, 451))
    samples = {tuple(stratified_sample(frames, 5, seed=s)) for s in range(10)}
    assert len(samples) > 1


def test_stratified_returns_all_when_n_large():
    assert stratified_sample([3, 1, 2], 10, seed=0) == [1, 2, 3]


def test_stratified_rejects_zero():
    with pytest.raises(FrameSpecError):
        stratified_sample([1, 2], 0, seed=0)
