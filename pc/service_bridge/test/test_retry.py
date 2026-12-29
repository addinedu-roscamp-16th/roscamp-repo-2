"""run_tx의 한 번 다시 하기 시험 (DB 없이, 가짜 풀)."""
import contextlib
import time

import pytest
from psycopg import errors
from service_bridge.core.retry import run_tx


class _FakePool:
    def connection(self):
        return contextlib.nullcontext(object())


def _deadline():
    return time.monotonic() + 2.5


def test_run_tx_retries_serialization_failure_once():
    calls = []

    def fn(conn):
        calls.append(1)
        if len(calls) == 1:
            raise errors.SerializationFailure("40001")
        return "ok"

    assert run_tx(_FakePool(), fn, _deadline()) == "ok"
    assert len(calls) == 2


def test_run_tx_raises_second_serialization_failure():
    calls = []

    def fn(conn):
        calls.append(1)
        raise errors.SerializationFailure("40001")

    with pytest.raises(errors.SerializationFailure):
        run_tx(_FakePool(), fn, _deadline())
    assert len(calls) == 2
