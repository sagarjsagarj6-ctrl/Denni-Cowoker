from dynamic_agents.api import dependencies


def test_service_initialization_recovers_interrupted_runs_once(monkeypatch, settings) -> None:
    class StubService:
        recovery_calls = 0

        def __init__(self, configured_settings) -> None:
            assert configured_settings is settings

        def recover_interrupted_runs(self) -> list[str]:
            self.recovery_calls += 1
            return ["run_interrupted"]

    service = StubService(settings)
    monkeypatch.setattr(dependencies, "OrchestrationService", lambda _settings: service)
    monkeypatch.setattr(dependencies, "get_settings", lambda: settings)
    monkeypatch.setattr(dependencies, "_service_instance", None)
    dependencies.get_service.cache_clear()

    try:
        assert dependencies.get_service() is service
        assert dependencies.get_service() is service
        assert dependencies.peek_service() is service
        assert service.recovery_calls == 1
    finally:
        dependencies.get_service.cache_clear()
