"""Embed Dynamic Agents in an application without using its FastAPI web API."""

import asyncio

from dynamic_agents import DynamicAgents
from dynamic_agents.config.settings import get_settings


async def main() -> None:
    async with DynamicAgents(get_settings()) as framework:
        run, resume_token = await framework.run(
            "Review an operational change and identify risks and required validation."
        )
        print(f"Status: {run.status.value}")
        print(f"Decision: {run.decision.outcome if run.decision else 'unavailable'}")
        print(f"Resume token: {resume_token}")


if __name__ == "__main__":
    asyncio.run(main())
