import time

from procurement.ids import uuid7


def test_uuid7_layout_and_order() -> None:
    first = uuid7()
    time.sleep(0.002)
    second = uuid7()
    assert first.version == second.version == 7
    assert first.variant == "specified in RFC 4122"
    assert first < second
    assert abs((first.int >> 80) - time.time() * 1000) < 5000
    assert len({uuid7() for _ in range(1000)}) == 1000
