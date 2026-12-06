"""Unit tests for the pure region planner of the protocol 0x05 read-modify-write."""

import pytest

from firestarter.page_size_gate import plan_aligned_region


@pytest.mark.parametrize(
    "start,length,page,expected",
    [
        (0, 128, 128, (0, 128, 0, 0)),
        (0, 64, 128, (0, 128, 0, 64)),
        (64, 64, 128, (0, 128, 64, 0)),
        (64, 128, 128, (0, 256, 64, 64)),
        (130, 1, 128, (128, 256, 2, 125)),
        (127, 2, 128, (0, 256, 127, 127)),
        (256, 256, 256, (256, 512, 0, 0)),
    ],
)
def test_plan_aligned_region(start, length, page, expected):
    got = plan_aligned_region(start, length, page)
    assert got == expected
    aligned_start, aligned_end, head, tail = got
    assert aligned_start % page == 0 and aligned_end % page == 0
    assert aligned_start + head == start
    assert aligned_end - tail == start + length


def test_plan_aligned_region_zero_length_is_empty():
    assert plan_aligned_region(5, 0, 128) == (5, 5, 0, 0)
