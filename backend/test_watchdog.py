import json

import pytest

from watchdog import monitor


def test_renewal_cannot_exceed_budget(tmp_path):
    path = tmp_path / "lease"
    path.write_text(json.dumps(dict(owner="owned", expires=104)))
    elapsed = 0
    calls = []

    def sleep(seconds):
        nonlocal elapsed
        elapsed += seconds
        path.write_text(json.dumps(dict(owner="owned", expires=120)))

    def stop():
        calls.append(elapsed)
        if len(calls) == 1:
            raise OSError()

    monitor(
        path, "owned", 108, stop, wall=lambda: 100, clock=lambda: elapsed, sleep=sleep
    )
    assert calls == [8, 9]
    with pytest.raises(ValueError):
        monitor(path, "other", 100, stop)
    assert calls == [8, 9]


def test_lost_lease(tmp_path):
    path = tmp_path / "lease"
    path.write_text(json.dumps(dict(owner="owned", expires=104)))
    elapsed = 0
    calls = []

    def sleep(seconds):
        nonlocal elapsed
        elapsed += seconds
        path.unlink(missing_ok=True)

    monitor(
        path,
        "owned",
        200,
        lambda: calls.append(elapsed),
        wall=lambda: 100,
        clock=lambda: elapsed,
        sleep=sleep,
    )
    assert calls == [4]


def test_explicit_extension_moves_cap_but_bad_lease_does_not(tmp_path):
    path = tmp_path / "lease"
    path.write_text(json.dumps(dict(owner="owned", expires=104)))
    elapsed = 0
    calls = []

    def sleep(seconds):
        nonlocal elapsed
        elapsed += seconds
        path.write_text(
            json.dumps(
                dict(owner="owned", expires=112 if elapsed == 2 else 200, extend_to=112)
            )
        )

    monitor(
        path,
        "owned",
        106,
        lambda: calls.append(elapsed),
        wall=lambda: 100,
        clock=lambda: elapsed,
        sleep=sleep,
    )
    assert calls == [12]
