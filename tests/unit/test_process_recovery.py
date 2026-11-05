import ctypes
import os

from dynamic_agents.core.orchestrator import _process_is_alive


def test_process_liveness_check_recognizes_current_process() -> None:
    assert _process_is_alive(os.getpid()) is True


def test_process_liveness_check_recognizes_missing_process(monkeypatch) -> None:
    if os.name == "nt":
        class FakeOpenProcess:
            def __call__(self, *_args):
                return None

        kernel = type("Kernel32", (), {})()
        kernel.OpenProcess = FakeOpenProcess()
        monkeypatch.setattr(ctypes, "WinDLL", lambda *_args, **_kwargs: kernel)
        monkeypatch.setattr(ctypes, "get_last_error", lambda: 87)
    else:
        def missing_process(_process_id, _signal):
            raise ProcessLookupError

        monkeypatch.setattr("dynamic_agents.core.orchestrator.os.kill", missing_process)
    assert _process_is_alive(12345) is False


def test_process_liveness_check_treats_access_denied_as_live(monkeypatch) -> None:
    if os.name == "nt":
        class FakeOpenProcess:
            def __call__(self, *_args):
                return None

        kernel = type("Kernel32", (), {})()
        kernel.OpenProcess = FakeOpenProcess()
        monkeypatch.setattr(ctypes, "WinDLL", lambda *_args, **_kwargs: kernel)
        monkeypatch.setattr(ctypes, "get_last_error", lambda: 5)
    else:
        def access_denied(_process_id, _signal):
            raise PermissionError

        monkeypatch.setattr("dynamic_agents.core.orchestrator.os.kill", access_denied)
    assert _process_is_alive(12345) is True
