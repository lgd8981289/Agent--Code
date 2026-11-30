"""Software Engineering Agent Runtime、Provider、边界校验与 FastAPI 接口测试。"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

from app.agent.agent_context_service import AgentContextService
from app.agent.agent_provider_service import AgentProviderService
from app.agent.agent_runtime_service import AgentRuntimeService
from app.agent.command_service import CommandService
from app.agent.decision_validator_service import DecisionValidatorService
from app.agent.deepseek_provider_service import DeepSeekProviderService
from app.agent.replay_provider_service import ReplayProviderService
from app.agent.result_validator_service import ResultValidatorService
from app.agent.run_store_service import RunStoreService
from app.agent.tool_registry_service import ToolRegistryService
from app.agent.workspace_service import WorkspaceService
from app.main import create_app

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def create_runtime():
    workspaces = WorkspaceService(PROJECT_ROOT)
    commands = CommandService(workspaces)
    store = RunStoreService(workspaces)
    context = AgentContextService()
    replay = ReplayProviderService()
    deepseek = DeepSeekProviderService(context)
    provider = AgentProviderService(replay, deepseek)
    decision_validator = DecisionValidatorService()
    tools = ToolRegistryService(workspaces, commands)
    validator = ResultValidatorService()
    runtime = AgentRuntimeService(
        workspaces=workspaces,
        store=store,
        provider=provider,
        decision_validator=decision_validator,
        tools=tools,
        validator=validator,
    )
    return runtime, workspaces, store, commands, decision_validator


async def wait_for_status(
    runtime: AgentRuntimeService,
    run_id: str,
    statuses: set[str],
    timeout_seconds: float = 12.0,
):
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        run = runtime.get_run(run_id)
        if run["status"] in statuses:
            return run
        await asyncio.sleep(0.05)
    raise AssertionError(f"等待 Agent Run 状态超时：{', '.join(sorted(statuses))}")


def cleanup_workspace(workspaces: WorkspaceService, run_id: str) -> None:
    path = workspaces.get_workspace_path(run_id)
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)


class SoftwareEngineeringAgentRuntimeTest(unittest.IsolatedAsyncioTestCase):
    async def test_priority_filter_completes_and_passes_checks(self) -> None:
        runtime, workspaces, *_ = create_runtime()
        created = await runtime.create_run("priority-filter")
        try:
            run = await wait_for_status(runtime, created["id"], {"completed", "human_handoff", "failed"})
            self.assertEqual(run["status"], "completed")
            self.assertIs(run["verification"]["testsPassed"], True)
            self.assertIs(run["verification"]["typecheckPassed"], True)
            self.assertEqual(
                run["verification"]["changedPaths"],
                [
                    "src/tasks/task_controller.py",
                    "src/tasks/task_service.py",
                    "src/tasks/task_types.py",
                ],
            )
            self.assertIsNotNone(run["report"])
            assert run["report"] is not None
            self.assertEqual(run["report"]["completedCriteria"], run["completionCriteria"])
        finally:
            await runtime.shutdown()
            cleanup_workspace(workspaces, created["id"])

    async def test_overdue_boundary_replans_to_v2_and_fixes_comparison(self) -> None:
        runtime, workspaces, *_ = create_runtime()
        created = await runtime.create_run("overdue-boundary")
        try:
            run = await wait_for_status(runtime, created["id"], {"completed", "human_handoff", "failed"})
            self.assertEqual(run["status"], "completed")
            self.assertEqual(run["plan"]["version"], 2)

            steps_by_id = {step["id"]: step for step in run["plan"]["steps"]}
            self.assertEqual(steps_by_id["fix-boundary"]["status"], "completed")
            self.assertEqual(steps_by_id["fix-boundary"]["createdInVersion"], 2)

            self.assertEqual(steps_by_id["inspect-completed-status"]["status"], "cancelled")
            self.assertEqual(steps_by_id["fix-completed-status"]["status"], "cancelled")
            self.assertEqual(steps_by_id["verify-overdue-v1"]["status"], "cancelled")

            self.assertEqual(steps_by_id["inspect-overdue-boundary"]["status"], "completed")
            self.assertEqual(steps_by_id["inspect-overdue-boundary"]["createdInVersion"], 2)
            self.assertEqual(
                steps_by_id["inspect-overdue-boundary"]["dependsOn"],
                ["reproduce-failure"],
            )

            self.assertEqual(steps_by_id["verify-overdue-v2"]["status"], "completed")
            self.assertEqual(steps_by_id["verify-overdue-v2"]["createdInVersion"], 2)
            self.assertEqual(
                steps_by_id["verify-overdue-v2"]["dependsOn"],
                ["fix-boundary"],
            )
            self.assertIs(run["verification"]["testsPassed"], True)
            self.assertIs(run["verification"]["typecheckPassed"], True)
            self.assertEqual(run["verification"]["changedPaths"], ["src/tasks/overdue.py"])
        finally:
            await runtime.shutdown()
            cleanup_workspace(workspaces, created["id"])

    async def test_legacy_cleanup_requires_approval_before_delete(self) -> None:
        runtime, workspaces, *_ = create_runtime()
        created = await runtime.create_run("legacy-cleanup")
        try:
            waiting = await wait_for_status(runtime, created["id"], {"waiting_approval"})
            target = workspaces.resolve_safe_path(waiting["id"], "src/legacy/legacy_task_mapper.py")

            self.assertIsNotNone(waiting["pendingApproval"])
            assert waiting["pendingApproval"] is not None
            self.assertEqual(waiting["pendingApproval"]["action"]["toolName"], "delete_file")
            self.assertTrue(target.exists())

            await runtime.decide_approval(waiting["id"], True)
            completed = await wait_for_status(runtime, waiting["id"], {"completed", "human_handoff", "failed"})

            self.assertEqual(completed["status"], "completed")
            self.assertEqual(
                completed["verification"]["deletedPaths"],
                ["src/legacy/legacy_task_mapper.py"],
            )
            self.assertIsNotNone(completed["report"])
            assert completed["report"] is not None
            self.assertEqual(
                completed["report"]["completedCriteria"],
                completed["completionCriteria"],
            )
            self.assertFalse(target.exists())
        finally:
            await runtime.shutdown()
            cleanup_workspace(workspaces, created["id"])

    async def test_approval_wait_time_excluded_from_budget(self) -> None:
        runtime, workspaces, store, *_ = create_runtime()
        created = await runtime.create_run("legacy-cleanup")
        try:
            waiting = await wait_for_status(runtime, created["id"], {"waiting_approval"})
            stored = store.get(waiting["id"])
            approval_started_at = (
                datetime.now(timezone.utc)
                - timedelta(milliseconds=stored["limits"]["maxDurationMs"] + 1_000)
            )
            iso_started_at = approval_started_at.isoformat().replace("+00:00", "Z")
            stored["startedAt"] = iso_started_at
            self.assertIsNotNone(stored["pendingApproval"])
            assert stored["pendingApproval"] is not None
            stored["pendingApproval"]["requestedAt"] = iso_started_at

            await runtime.decide_approval(waiting["id"], True)
            completed = await wait_for_status(runtime, waiting["id"], {"completed", "human_handoff", "failed"})

            self.assertEqual(completed["status"], "completed")
            self.assertGreater(completed["usage"]["approvalWaitMs"], stored["limits"]["maxDurationMs"])
        finally:
            await runtime.shutdown()
            cleanup_workspace(workspaces, created["id"])

    async def test_rejecting_approval_stops_run_without_deleting_file(self) -> None:
        runtime, workspaces, *_ = create_runtime()
        created = await runtime.create_run("legacy-cleanup")
        try:
            waiting = await wait_for_status(runtime, created["id"], {"waiting_approval"})
            target = workspaces.resolve_safe_path(waiting["id"], "src/legacy/legacy_task_mapper.py")

            stopped = await runtime.decide_approval(waiting["id"], False)
            self.assertEqual(stopped["status"], "stopped")
            self.assertIsNotNone(stopped["report"])
            assert stopped["report"] is not None
            self.assertEqual(stopped["report"]["completedCriteria"], [])
            self.assertTrue(target.exists())
        finally:
            await runtime.shutdown()
            cleanup_workspace(workspaces, created["id"])

    async def test_rejects_path_traversal_outside_workspace(self) -> None:
        runtime, workspaces, *_ = create_runtime()
        created = await runtime.create_run("priority-filter")
        try:
            with self.assertRaises(ValueError) as ctx:
                await workspaces.read(created["id"], "../../pyproject.toml")
            self.assertIn("越过工作区边界", str(ctx.exception))
            await runtime.cancel_run(created["id"])
        finally:
            await runtime.shutdown()
            cleanup_workspace(workspaces, created["id"])

    async def test_deepseek_provider_retries_on_429_and_parses_action(self) -> None:
        runtime, workspaces, *_ = create_runtime()
        created = await runtime.create_run("priority-filter")
        await runtime.cancel_run(created["id"])

        previous_key = os.environ.get("DEEPSEEK_API_KEY")
        os.environ["DEEPSEEK_API_KEY"] = "test-key"
        request_count = 0

        async def handler(request: httpx.Request) -> httpx.Response:
            nonlocal request_count
            request_count += 1
            body: dict[str, Any] = json.loads(request.content.decode("utf-8"))

            self.assertEqual(str(request.url), "https://api.deepseek.com/chat/completions")
            self.assertEqual(body["model"], "deepseek-v4-flash")
            self.assertEqual(body["response_format"], {"type": "json_object"})
            self.assertEqual(body["thinking"], {"type": "enabled"})
            self.assertEqual(body["reasoning_effort"], "high")
            self.assertIn(created["requirement"], body["messages"][1]["content"])

            if request_count == 1:
                return httpx.Response(
                    429,
                    json={"error": {"message": "访问量暂时过大"}},
                )

            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "content": json.dumps(
                                    {
                                        "type": "action",
                                        "toolName": "list_files",
                                        "arguments": {},
                                        "stepId": "reproduce-and-inspect",
                                        "reasoning": "先确认工作区结构。",
                                        "completesStepIds": [],
                                    },
                                    ensure_ascii=False,
                                )
                            }
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 100,
                        "completion_tokens": 20,
                        "total_tokens": 120,
                    },
                },
            )

        try:
            provider = DeepSeekProviderService(
                AgentContextService(),
                transport=httpx.MockTransport(handler),
                retry_base_delay_ms=1,
            )
            result = await provider.next(runtime.get_run(created["id"]))

            self.assertEqual(request_count, 2)
            self.assertEqual(result["source"], "ai")
            self.assertEqual(
                result["usage"],
                {
                    "promptTokens": 100,
                    "completionTokens": 20,
                    "totalTokens": 120,
                },
            )
            self.assertEqual(result["decision"]["type"], "action")
            assert result["decision"]["type"] == "action"
            self.assertEqual(result["decision"]["action"]["toolName"], "list_files")
            self.assertEqual(result["decision"]["action"]["reasoning"], "先确认工作区结构。")
        finally:
            await runtime.shutdown()
            if previous_key is None:
                os.environ.pop("DEEPSEEK_API_KEY", None)
            else:
                os.environ["DEEPSEEK_API_KEY"] = previous_key
            cleanup_workspace(workspaces, created["id"])

    async def test_decision_validator_enforces_workspace_and_tool_boundaries(self) -> None:
        runtime, workspaces, _, _, decision_validator = create_runtime()
        created = await runtime.create_run("priority-filter")
        await runtime.cancel_run(created["id"])
        run = runtime.get_run(created["id"])
        try:
            with self.assertRaises(ValueError) as patch_ctx:
                decision_validator.validate(
                    run,
                    {
                        "type": "action",
                        "action": {
                            "id": "a1",
                            "toolName": "apply_patch",
                            "arguments": {
                                "path": "tests/test_task_service.py",
                                "replacements": [{"search": "a", "replacement": "b"}],
                            },
                            "reasoning": "尝试改写测试。",
                        },
                    },
                )
            self.assertIn("不允许修改文件", str(patch_ctx.exception))

            with self.assertRaises(ValueError) as delete_ctx:
                decision_validator.validate(
                    run,
                    {
                        "type": "action",
                        "action": {
                            "id": "a2",
                            "toolName": "delete_file",
                            "arguments": {"path": "src/tasks/task_service.py"},
                            "reasoning": "尝试删除核心文件。",
                        },
                    },
                )
            self.assertIn("不允许删除文件", str(delete_ctx.exception))

            with self.assertRaises(ValueError) as args_ctx:
                decision_validator.validate(
                    run,
                    {
                        "type": "action",
                        "action": {
                            "id": "a3",
                            "toolName": "run_tests",
                            "arguments": {"pattern": "all"},
                            "reasoning": "传参测试。",
                        },
                    },
                )
            self.assertIn("不接收参数", str(args_ctx.exception))

            with self.assertRaises(ValueError) as replan_ctx:
                decision_validator.validate(
                    run,
                    {
                        "type": "replan",
                        "reason": "缺少证据",
                        "evidenceIds": ["missing-obs"],
                        "newSteps": [
                            {
                                "id": "extra-step",
                                "title": "补充步骤",
                                "description": "补充",
                                "dependsOn": [],
                            }
                        ],
                    },
                )
            self.assertIn("不存在的证据", str(replan_ctx.exception))
        finally:
            await runtime.shutdown()
            cleanup_workspace(workspaces, created["id"])

    async def test_command_service_typecheck_lint_and_build(self) -> None:
        runtime, workspaces, _, commands, _ = create_runtime()
        created = await runtime.create_run("priority-filter")
        await runtime.cancel_run(created["id"])
        try:
            typecheck_ok = await commands.run_typecheck(created["id"])
            self.assertTrue(typecheck_ok["passed"], typecheck_ok["stderr"])

            lint_ok = await commands.run_lint(created["id"])
            self.assertTrue(lint_ok["passed"], lint_ok["stderr"])

            build_ok = await commands.run_build(created["id"])
            self.assertTrue(build_ok["passed"], build_ok["stderr"])

            await workspaces.apply_replacements(
                created["id"],
                "src/tasks/task_types.py",
                [
                    {
                        "search": "class TaskFilters(TypedDict, total=False):\n    status: NotRequired[TaskStatus]",
                        "replacement": "class TaskFilters(TypedDict, total=False):\n    status: NotRequired[UnknownTypeName]",
                    }
                ],
            )
            typecheck_fail = await commands.run_typecheck(created["id"])
            self.assertFalse(typecheck_fail["passed"])
            self.assertNotEqual(typecheck_fail["exitCode"], 0)
        finally:
            await runtime.shutdown()
            cleanup_workspace(workspaces, created["id"])

    async def test_fastapi_routes_lifecycle(self) -> None:
        application = create_app(PROJECT_ROOT)
        created_run_ids: list[str] = []
        try:
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=application),
                base_url="http://test",
            ) as client:
                health = await client.get("/api/health")
                self.assertEqual(health.status_code, 200)
                self.assertEqual(
                    health.json(),
                    {"ok": True, "service": "software-engineering-agent"},
                )

                scenarios_resp = await client.get("/api/scenarios")
                self.assertEqual(scenarios_resp.status_code, 200)
                self.assertEqual(
                    [item["id"] for item in scenarios_resp.json()],
                    ["priority-filter", "overdue-boundary", "legacy-cleanup"],
                )

                tools_resp = await client.get("/api/tools")
                self.assertEqual(tools_resp.status_code, 200)
                self.assertEqual(len(tools_resp.json()), 11)

                cap_resp = await client.get("/api/capabilities")
                self.assertEqual(cap_resp.status_code, 200)
                self.assertIn("ai", cap_resp.json())
                self.assertTrue(cap_resp.json()["replay"]["available"])

                bad_resp = await client.post("/api/runs", json={})
                self.assertEqual(bad_resp.status_code, 400)
                self.assertIn("scenarioId", bad_resp.json()["message"])

                create_resp = await client.post(
                    "/api/runs",
                    json={"scenarioId": "priority-filter", "mode": "replay"},
                )
                self.assertEqual(create_resp.status_code, 200)
                run_id = create_resp.json()["id"]
                created_run_ids.append(run_id)

                get_resp = await client.get(f"/api/runs/{run_id}")
                self.assertEqual(get_resp.status_code, 200)
                self.assertEqual(get_resp.json()["id"], run_id)

                cancel_resp = await client.post(f"/api/runs/{run_id}/cancel")
                self.assertEqual(cancel_resp.status_code, 200)
                self.assertIn(
                    cancel_resp.json()["status"],
                    {"cancelled", "completed", "human_handoff"},
                )
        finally:
            await application.state.runtime.shutdown()
            for run_id in created_run_ids:
                cleanup_workspace(application.state.workspaces, run_id)


if __name__ == "__main__":
    unittest.main()
