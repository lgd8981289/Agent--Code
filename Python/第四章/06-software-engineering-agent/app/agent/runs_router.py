"""FastAPI /api 路由：提供场景、能力、工具目录与 Agent Run 生命周期接口。"""

from __future__ import annotations

from typing import Any, cast

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.agent.agent_provider_service import AgentProviderService
from app.agent.agent_runtime_service import AgentRuntimeService
from app.agent.agent_types import RunMode
from app.agent.scenarios import SCENARIOS
from app.agent.tool_registry_service import ToolRegistryService


def _bad_request(message: str) -> JSONResponse:
    return JSONResponse(status_code=400, content={"message": message})


async def _read_json_object(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError as error:
        raise ValueError("请求体必须是合法 JSON。") from error
    if not isinstance(body, dict):
        raise ValueError("请求体必须是 JSON 对象。")
    return body


def create_runs_router(
    runtime: AgentRuntimeService,
    providers: AgentProviderService,
    tools: ToolRegistryService,
) -> APIRouter:
    """构建挂载在 /api 前缀下的 Agent 路由。"""

    router = APIRouter(prefix="/api")

    @router.get("/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "service": "software-engineering-agent"}

    @router.get("/scenarios")
    def list_scenarios() -> list[dict[str, Any]]:
        return [
            {
                "id": scenario["id"],
                "title": scenario["title"],
                "shortDescription": scenario["shortDescription"],
                "requirement": scenario["requirement"],
                "category": scenario["category"],
                "completionCriteria": scenario["completionCriteria"],
            }
            for scenario in SCENARIOS
        ]

    @router.get("/tools")
    def list_tools() -> list[dict[str, Any]]:
        return [dict(item) for item in tools.list()]

    @router.get("/capabilities")
    def capabilities() -> dict[str, Any]:
        return providers.capabilities()

    @router.get("/runs")
    def list_runs() -> list[dict[str, Any]]:
        return [dict(run) for run in runtime.list_runs()]

    @router.post("/runs")
    async def create_run(request: Request) -> Any:
        try:
            body = await _read_json_object(request)
            scenario_id = body.get("scenarioId")
            if not isinstance(scenario_id, str) or not scenario_id.strip():
                return _bad_request("scenarioId 不能为空。")

            mode = body.get("mode")
            if mode is not None and mode not in {"ai", "replay"}:
                raise ValueError("mode 只能是 ai 或 replay。")

            requirement = body.get("requirement")
            if requirement is not None and not isinstance(requirement, str):
                raise ValueError("requirement 必须是字符串。")

            run = await runtime.create_run(
                scenario_id,
                requirement=requirement,
                mode=cast(RunMode | None, mode),
            )
            return dict(run)
        except Exception as error:
            return _bad_request(str(error) or "请求处理失败。")

    @router.get("/runs/{run_id}")
    def get_run(run_id: str) -> Any:
        try:
            return dict(runtime.get_run(run_id))
        except Exception as error:
            return _bad_request(str(error) or "请求处理失败。")

    @router.post("/runs/{run_id}/approval")
    async def approve(run_id: str, request: Request) -> Any:
        try:
            body = await _read_json_object(request)
            approved = body.get("approved")
            if not isinstance(approved, bool):
                return _bad_request("approved 必须是布尔值。")
            run = await runtime.decide_approval(run_id, approved)
            return dict(run)
        except Exception as error:
            return _bad_request(str(error) or "请求处理失败。")

    @router.post("/runs/{run_id}/cancel")
    async def cancel(run_id: str) -> Any:
        try:
            run = await runtime.cancel_run(run_id)
            return dict(run)
        except Exception as error:
            return _bad_request(str(error) or "请求处理失败。")

    return router
