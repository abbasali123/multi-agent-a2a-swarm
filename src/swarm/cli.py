"""`swarm agent <name> | supervisor | compare`"""

from __future__ import annotations

import argparse
import asyncio
import logging

from swarm.agents.specs import SPECS
from swarm.config import get_settings


def main() -> None:
    p = argparse.ArgumentParser(prog="swarm")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("agent", help="run one agent service")
    a.add_argument("name", choices=sorted(SPECS))
    a.add_argument("--port", type=int)
    a.add_argument("--host", default="0.0.0.0")
    s = sub.add_parser("supervisor", help="run the supervisor API")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--host", default="0.0.0.0")
    sub.add_parser("compare", help="run both supervisors over the scenarios and print the report")
    args = p.parse_args()
    cfg = get_settings()
    logging.basicConfig(
        level=cfg.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )

    if args.cmd == "agent":
        import uvicorn

        from swarm.agents.service import create_agent_app

        port = args.port or SPECS[args.name].port
        app, _, _ = create_agent_app(args.name, cfg, port=port)
        uvicorn.run(app, host=args.host, port=port, log_level=cfg.log_level.lower())
    elif args.cmd == "supervisor":
        import uvicorn

        uvicorn.run(
            "swarm.supervisor.main:app",
            host=args.host,
            port=args.port,
            log_level=cfg.log_level.lower(),
        )
    else:
        from swarm.compare import run_comparison, to_markdown
        from swarm.supervisor.lg import LangGraphSupervisor
        from swarm.supervisor.pai import PydanticAISupervisor
        from swarm.supervisor.registry import Registry

        async def go() -> None:
            reg = Registry(cfg)
            sups = {"langgraph": LangGraphSupervisor(cfg), "pydanticai": PydanticAISupervisor(cfg)}
            report = await run_comparison(reg, sups, "openai" if cfg.use_real_llm else "offline")  # type: ignore[arg-type]
            print(to_markdown(report))
            await reg.close()

        asyncio.run(go())


if __name__ == "__main__":
    main()
