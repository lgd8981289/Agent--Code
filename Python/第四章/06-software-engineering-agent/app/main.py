"""FastAPI 应用入口：装配 Agent Runtime、加载本地 .env 并托管构建后的前端。"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.agent.agent_context_service import AgentContextService
from app.agent.agent_provider_service import AgentProviderService
from app.agent.agent_runtime_service import AgentRuntimeService
from app.agent.command_service import CommandService
from app.agent.decision_validator_service import DecisionValidatorService
from app.agent.deepseek_provider_service import DeepSeekProviderService
from app.agent.replay_provider_service import ReplayProviderService
from app.agent.result_validator_service import ResultValidatorService
from app.agent.run_store_service import RunStoreService
from app.agent.runs_router import create_runs_router
from app.agent.tool_registry_service import ToolRegistryService
from app.agent.workspace_service import WorkspaceService

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def load_env_file(env_path: Path | None = None) -> None:
    """用标准库读取项目根目录的 .env（不存在时安静跳过以支持 Replay 模式）。"""

    path = env_path or (PROJECT_ROOT / ".env")
    if not path.is_file():
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)


def create_app(project_root: Path | None = None) -> FastAPI:
    """构建完整装配后的 FastAPI 实例。"""

    resolved_root = (project_root or PROJECT_ROOT).resolve()
    load_env_file(resolved_root / ".env")

    workspaces = WorkspaceService(resolved_root)
    commands = CommandService(workspaces)
    store = RunStoreService(workspaces)
    context = AgentContextService()
    replay = ReplayProviderService()
    deepseek = DeepSeekProviderService(context)
    providers = AgentProviderService(replay, deepseek)
    decision_validator = DecisionValidatorService()
    tools = ToolRegistryService(workspaces, commands)
    result_validator = ResultValidatorService()
    runtime = AgentRuntimeService(
        workspaces=workspaces,
        store=store,
        provider=providers,
        decision_validator=decision_validator,
        tools=tools,
        validator=result_validator,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            await runtime.shutdown()

    application = FastAPI(title="Software Engineering Agent", lifespan=lifespan)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    application.state.runtime = runtime
    application.state.workspaces = workspaces
    application.state.store = store
    application.include_router(create_runs_router(runtime, providers, tools))

    web_dist = resolved_root / "web-dist"
    if (web_dist / "index.html").is_file():
        application.mount("/", StaticFiles(directory=str(web_dist), html=True), name="static")

    return application


app = create_app()


def main() -> None:
    port = int(os.environ.get("PORT", "4300"))
    host = os.environ.get("HOST", "127.0.0.1")
    print(f"Software Engineering Agent API: http://localhost:{port}/api")
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
