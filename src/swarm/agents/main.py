"""ASGI entry for an agent service: `AGENT=flights uvicorn swarm.agents.main:app`."""

import os

from swarm.agents.service import create_agent_app

app, _, _ = create_agent_app(os.environ["AGENT"])
