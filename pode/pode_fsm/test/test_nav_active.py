"""Nav2 lifecycle이 active인지 묻는 ActiveCheck.

콜백 안에서 기다리지 않고 다음 poll에서 답을 읽는다."""
from pode_fsm.nav_active import ActiveCheck


class Answer:
    def __init__(self, success):
        self.success = success


class Future:
    def __init__(self):
        self.result_value = None
        self.finished = False

    def done(self):
        return self.finished

    def result(self):
        return self.result_value

    def answer(self, success):
        self.result_value, self.finished = Answer(success), True


class Client:
    def __init__(self, ready=True):
        self.ready = ready
        self.calls: list[Future] = []
        self.dropped: list[Future] = []

    def service_is_ready(self):
        return self.ready

    def call_async(self, _request):
        self.calls.append(Future())
        return self.calls[-1]

    def remove_pending_request(self, future):
        self.dropped.append(future)


def test_without_the_service_it_is_not_active_and_asks_nothing():
    client = Client(ready=False)
    check = ActiveCheck(client, object(), period_s=0.5)
    assert check.poll(0.0) is False
    assert client.calls == []


def test_an_inactive_answer_is_not_active_and_it_asks_again_after_the_period():
    client = Client()
    check = ActiveCheck(client, object(), period_s=0.5)
    assert check.poll(0.0) is False
    client.calls[0].answer(False)
    assert check.poll(0.1) is False
    assert check.poll(0.2) is False
    assert len(client.calls) == 1, "asks at most once per period"
    assert check.poll(0.5) is False
    assert len(client.calls) == 2


def test_an_active_answer_is_active():
    client = Client()
    check = ActiveCheck(client, object(), period_s=0.5)
    check.poll(0.0)
    client.calls[0].answer(True)
    assert check.poll(0.05) is True


def test_an_unanswered_question_is_dropped_and_asked_again_after_the_timeout():
    client = Client()
    check = ActiveCheck(client, object(), period_s=0.5, timeout_s=2.0)
    check.poll(0.0)
    assert check.poll(1.9) is False and len(client.calls) == 1, "still waiting"
    assert client.dropped == [], "does not drop before the timeout"
    assert check.poll(2.0) is False
    assert client.dropped == [client.calls[0]] and len(client.calls) == 2
    client.calls[1].answer(True)
    assert check.poll(2.05) is True


def test_the_timeout_is_not_shorter_than_the_period():
    import pytest
    with pytest.raises(ValueError):
        ActiveCheck(Client(), object(), period_s=0.5, timeout_s=0.4)


def test_an_answer_slower_than_the_period_still_counts():
    # 답이 매번 period보다 늦게 와도(예: 0.6 s) 그 답을 기다려 읽어야 한다. 0.5 s마다 지우고
    # 다시 물으면 답을 한 번도 읽지 못해 Nav2가 active여도 LOCALIZING에 머문다(12-01 Codex)
    client = Client()
    check = ActiveCheck(client, object(), period_s=0.5)
    check.poll(0.0)
    assert check.poll(0.55) is False
    assert client.dropped == [] and len(client.calls) == 1, "keeps waiting for the pending answer"
    client.calls[0].answer(True)
    assert check.poll(0.6) is True


def test_a_failed_call_is_not_active():
    client = Client()
    check = ActiveCheck(client, object(), period_s=0.5)
    check.poll(0.0)
    client.calls[0].finished = True  # 답 없이 끝남(result None)
    assert check.poll(0.1) is False
