"""Hardware sessions must agree with the CPU and may fail without anyone noticing."""

from types import SimpleNamespace

import numpy as np
import pytest

from framesift import accel


class Fake:
    def __init__(self, offset=0.0, error=None, providers=("CoreMLExecutionProvider", "CPUExecutionProvider")):
        self.offset, self.error, self.providers, self.calls = offset, error, list(providers), 0

    def get_providers(self):
        return self.providers

    def get_inputs(self):
        return [SimpleNamespace(name="images")]

    def run(self, names, feeds):
        self.calls += 1
        if self.error:
            raise self.error
        return [feeds["images"] + self.offset]


@pytest.fixture
def switched_on(monkeypatch):
    monkeypatch.setattr(accel, "available", lambda: True)
    monkeypatch.setattr(accel, "_enabled", True)


def wrap(fast, cpu):
    ort = SimpleNamespace(InferenceSession=lambda *args, **kwargs: fast)
    return accel.wrap(ort, "model.onnx", None, cpu, (1, 3, 4, 4))


def test_an_agreeing_accelerator_is_used_and_a_later_failure_returns_to_the_cpu(switched_on):
    fast, cpu = Fake(offset=0.001), Fake()
    session = wrap(fast, cpu)
    assert session.accelerated
    feeds = {"images": np.ones((1, 3, 4, 4), np.float32)}
    before = cpu.calls
    session.run(None, feeds)
    assert cpu.calls == before
    fast.error = RuntimeError("device lost")
    assert session.run(None, feeds)[0] == pytest.approx(1) and not session.accelerated
    calls = fast.calls
    session.run(None, feeds)
    assert fast.calls == calls, "a failed device is not tried again"


@pytest.mark.parametrize("fast", [Fake(offset=1.0), Fake(error=RuntimeError("no")), Fake(providers=["CPUExecutionProvider"])])
def test_a_wrong_or_unavailable_accelerator_leaves_the_cpu_session(switched_on, fast):
    cpu = Fake()
    assert wrap(fast, cpu) is cpu


def test_switched_off(switched_on, monkeypatch):
    monkeypatch.setattr(accel, "_enabled", False)
    cpu = Fake()
    assert wrap(Fake(), cpu) is cpu
