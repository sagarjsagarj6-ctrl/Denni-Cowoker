"""Run and resume a simple request with the configured model provider."""

import asyncio

from rich.console import Console

from dynamic_agents.config.settings import get_settings
from dynamic_agents.core.orchestrator import OrchestrationService
from dynamic_agents.input.envelope import make_envelope

console = Console()


async def main() -> None:
    settings = get_settings()
    if provider_error := settings.provider_error():
        raise RuntimeError(f"Configure a model provider before running this example: {provider_error}")
    service = OrchestrationService(settings)
    request = "Review an operational change and identify risks and required validation."

    run, token = await service.run(make_envelope(request))
    console.print(f"Run status: {run.status.value}")
    console.print(f"Decision: {run.decision.outcome if run.decision else 'unavailable'}")
    console.print(f"Resume token: {token}")

    resumed, _new_token = await service.resume(
        token=token,
        new_request="Summarize the remaining validation steps.",
    )
    console.print(f"Resumed run status: {resumed.status.value}")


if __name__ == "__main__":
    asyncio.run(main())
