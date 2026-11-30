"""Agent Runtime 主循环：状态机、预算控制、审批暂停/恢复、Replan 与完成验收。"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from app.agent.agent_provider_service import AgentProviderService
from app.agent.agent_types import (
    AgentRun,
    ExecutionFailure,
    FinalReport,
    PlanStep,
    ProviderResult,
    ReplanTemplate,
    RunLimits,
    RunMode,
    RunStatus,
    ToolAction,
    ToolObservation,
    TraceEvent,
)
from app.agent.decision_validator_service import DecisionValidatorService
from app.agent.result_validator_service import ResultValidatorService
from app.agent.run_store_service import RunStoreService
from app.agent.scenarios import get_scenario
from app.agent.tool_registry_service import ToolRegistryService
from app.agent.workspace_service import WorkspaceService

DEFAULT_LIMITS: RunLimits = {
    "maxIterations": 30,
    "maxToolCalls": 25,
    "maxFilesChanged": 8,
    "maxDurationMs": 120_000,
    "maxSameAction": 2,
}

ACTIVE_STATUSES: set[RunStatus] = {
    "created",
    "planning",
    "running",
    "waiting_approval",
}

SCHEDULE_DELAY_SECONDS = 0.05
STEP_PAUSE_SECONDS = 0.05


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class AgentRuntimeService:
    """软件开发 Agent 的核心调度器与执行边界守门人。"""

    def __init__(
        self,
        workspaces: WorkspaceService,
        store: RunStoreService,
        provider: AgentProviderService,
        decision_validator: DecisionValidatorService,
        tools: ToolRegistryService,
        validator: ResultValidatorService,
    ) -> None:
        self.workspaces = workspaces
        self.store = store
        self.provider = provider
        self.decision_validator = decision_validator
        self.tools = tools
        self.validator = validator
        self._active_executions: set[str] = set()
        self._tasks: set[asyncio.Task[None]] = set()

    def list_runs(self) -> list[AgentRun]:
        return self.store.list()

    def get_run(self, run_id: str) -> AgentRun:
        return copy.deepcopy(self.store.get(run_id))

    async def create_run(
        self,
        scenario_id: str,
        *,
        requirement: str | None = None,
        mode: RunMode | None = None,
    ) -> AgentRun:
        """校验参数、创建隔离工作区并调度一次新的 Agent Run。"""

        scenario = get_scenario(scenario_id)
        resolved_mode: RunMode = mode or "replay"
        resolved_requirement = (requirement if requirement is not None else scenario["requirement"]).strip()

        if not resolved_requirement:
            raise ValueError("任务需求不能为空。")
        if len(resolved_requirement) > 1_000:
            raise ValueError("任务需求不能超过 1000 个字符。")

        self.provider.assert_available(resolved_mode)

        run_id = str(uuid4())
        now = _utc_now()

        run: AgentRun = {
            "id": run_id,
            "scenarioId": scenario_id,
            "title": scenario["title"],
            "requirement": resolved_requirement,
            "mode": resolved_mode,
            "model": None,
            "status": "planning",
            "createdAt": now,
            "updatedAt": now,
            "startedAt": now,
            "completionCriteria": list(scenario["completionCriteria"]),
            "plan": {
                "version": 1,
                "goal": resolved_requirement,
                "status": "active",
                "steps": [
                    {
                        **copy.deepcopy(step),
                        "status": "pending",
                        "createdInVersion": 1,
                    }
                    for step in scenario["initialSteps"]
                ],
            },
            "limits": copy.deepcopy(DEFAULT_LIMITS),
            "usage": {
                "iterations": 0,
                "toolCalls": 0,
                "commandRuns": 0,
                "filesRead": 0,
                "filesChanged": 0,
                "approvalWaitMs": 0,
                "recoveryCount": 0,
                "modelCalls": 0,
                "promptTokens": 0,
                "completionTokens": 0,
                "modelLatencyMs": 0,
            },
            "trace": [],
            "observations": [],
            "failures": [],
            "pendingApproval": None,
            "approvedActionIds": [],
            "rejectedActionIds": [],
            "actionFingerprints": {},
            "playbookCursor": 0,
            "verification": {
                "testsPassed": None,
                "typecheckPassed": None,
                "lintPassed": None,
                "buildPassed": None,
                "changedPaths": [],
                "deletedPaths": [],
            },
            "report": None,
            "stopReason": None,
        }

        await self.workspaces.create(run_id, scenario)

        self._add_trace(
            run,
            type="plan",
            title="创建任务计划",
            summary=f"Plan v1 包含 {len(run['plan']['steps'])} 个步骤。",
            status="info",
            data={
                "version": 1,
                "steps": copy.deepcopy(run["plan"]["steps"]),
                "mode": resolved_mode,
            },
        )

        self._add_trace(
            run,
            type="run",
            title="使用 AI 模式执行" if resolved_mode == "ai" else "使用 Replay 模式执行",
            summary=(
                "每一轮 Action 由 DeepSeek 模型根据当前代码和 Observation 动态生成。"
                if resolved_mode == "ai"
                else "按照预设决策轨迹复现实验，不产生模型调用费用。"
            ),
            status="info",
            data={"requirement": resolved_requirement},
        )

        run["status"] = "running"
        await self.store.save(run)
        self._schedule(run_id)
        return self.get_run(run_id)

    async def decide_approval(self, run_id: str, approved: bool) -> AgentRun:
        """处理等待中的高风险工具审批：拒绝则停止，批准则扣减等待耗时并继续调度。"""

        run = self.store.get(run_id)
        pending = run["pendingApproval"]

        if not pending or run["status"] != "waiting_approval":
            raise ValueError("当前 Agent Run 没有等待处理的审批。")

        if not approved:
            run["pendingApproval"] = None
            run["rejectedActionIds"].append(pending["action"]["id"])
            self._add_trace(
                run,
                type="approval",
                title="用户拒绝高风险操作",
                summary=f"{pending['action']['toolName']} 未执行，任务已停止。",
                status="warning",
                toolName=pending["action"]["toolName"],
            )
            self._finish(run, "stopped", "用户拒绝了高风险操作。")
            await self.store.save(run)
            return self.get_run(run_id)

        wait_ms = max(
            0,
            round((datetime.now(timezone.utc) - _parse_iso(pending["requestedAt"])).total_seconds() * 1000),
        )
        run["usage"]["approvalWaitMs"] = run["usage"].get("approvalWaitMs", 0) + wait_ms
        run["approvedActionIds"].append(pending["action"]["id"])
        run["status"] = "running"

        self._add_trace(
            run,
            type="approval",
            title="用户批准高风险操作",
            summary=f"{pending['action']['toolName']} 已获准执行。",
            status="success",
            toolName=pending["action"]["toolName"],
        )

        await self.store.save(run)
        self._schedule(run_id)
        return self.get_run(run_id)

    async def cancel_run(self, run_id: str) -> AgentRun:
        """主动取消仍在运行或等待审批的任务。"""

        run = self.store.get(run_id)
        if run["status"] not in ACTIVE_STATUSES:
            return self.get_run(run_id)

        run["pendingApproval"] = None
        self._finish(run, "cancelled", "用户主动停止了本次 Agent Run。")
        await self.store.save(run)
        return self.get_run(run_id)

    async def shutdown(self) -> None:
        """应用关闭时取消尚未结束的后台调度任务。"""

        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _schedule(self, run_id: str) -> None:
        async def _runner() -> None:
            try:
                await asyncio.sleep(SCHEDULE_DELAY_SECONDS)
                await self._execute(run_id)
            except asyncio.CancelledError:
                return

        task = asyncio.create_task(_runner())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _execute(self, run_id: str) -> None:
        if run_id in self._active_executions:
            return
        self._active_executions.add(run_id)

        try:
            run = self.store.get(run_id)

            while run["status"] == "running":
                budget_reason = self._check_budgets(run)
                if budget_reason:
                    self._finish(run, "human_handoff", budget_reason)
                    await self.store.save(run)
                    break

                run["usage"]["iterations"] += 1

                approved_action = self._get_approved_pending_action(run)
                if approved_action is not None:
                    provider_result: ProviderResult = {
                        "decision": {"type": "action", "action": approved_action},
                        "source": run["mode"],
                        "model": run["model"],
                    }
                else:
                    provider_result = await self.provider.next(run)

                if run["status"] != "running":
                    break

                self._record_provider_result(run, provider_result)
                self.decision_validator.validate(run, provider_result["decision"])

                decision = provider_result["decision"]

                if decision["type"] == "replan":
                    self._apply_replan(run, decision)
                    if provider_result["source"] == "replay":
                        run["playbookCursor"] += 1
                    await self.store.save(run)
                    await asyncio.sleep(STEP_PAUSE_SECONDS)
                    continue

                if decision["type"] == "final":
                    await self._complete(run, decision["summary"])
                    await self.store.save(run)
                    break

                action = decision["action"]
                fingerprint = _fingerprint_action(action)
                repeated = (
                    run["actionFingerprints"].get(fingerprint, 1)
                    if approved_action is not None
                    else run["actionFingerprints"].get(fingerprint, 0) + 1
                )
                if approved_action is None:
                    run["actionFingerprints"][fingerprint] = repeated

                self._add_trace(
                    run,
                    type="decision",
                    title=(
                        "继续执行已经批准的 Action"
                        if approved_action is not None
                        else (
                            "模型提出下一步 Action"
                            if provider_result["source"] == "ai"
                            else "Replay 返回下一步 Action"
                        )
                    ),
                    summary=action["reasoning"],
                    status="info",
                    stepId=action.get("stepId"),
                    toolName=action["toolName"],
                    data={"arguments": copy.deepcopy(action["arguments"])},
                )

                if repeated > run["limits"]["maxSameAction"]:
                    self._finish(run, "human_handoff", "相同 Action 重复次数超过预算。")
                    await self.store.save(run)
                    break

                if (
                    self.tools.requires_approval(action["toolName"])
                    and action["id"] not in run["approvedActionIds"]
                ):
                    description = f"Agent 准备执行 {action['toolName']}：{action['reasoning']}"
                    run["pendingApproval"] = {
                        "action": action,
                        "risk": "high",
                        "title": "需要人工批准高风险操作",
                        "description": description,
                        "requestedAt": _utc_now(),
                    }
                    run["status"] = "waiting_approval"

                    self._add_trace(
                        run,
                        type="approval",
                        title="执行已暂停，等待人工审批",
                        summary=description,
                        status="warning",
                        stepId=action.get("stepId"),
                        toolName=action["toolName"],
                        data={"arguments": copy.deepcopy(action["arguments"])},
                    )
                    await self.store.save(run)
                    break

                await self._execute_action(run, action, provider_result["source"])
                await self.store.save(run)
                await asyncio.sleep(STEP_PAUSE_SECONDS)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            run = self.store.get(run_id)
            if run["status"] in ACTIVE_STATUSES:
                self._finish(run, "failed", str(error) or "Agent Runtime 执行失败。")
                await self.store.save(run)
        finally:
            self._active_executions.discard(run_id)

    async def _execute_action(
        self,
        run: AgentRun,
        action: ToolAction,
        source: RunMode,
    ) -> None:
        run["usage"]["toolCalls"] += 1
        if action["toolName"].startswith("run_"):
            run["usage"]["commandRuns"] += 1

        self._mark_step_running(run, action.get("stepId"))

        self._add_trace(
            run,
            type="action",
            title=f"执行工具：{action['toolName']}",
            summary=_format_arguments(action["arguments"]),
            status="info",
            stepId=action.get("stepId"),
            toolName=action["toolName"],
            data={"arguments": copy.deepcopy(action["arguments"])},
        )

        try:
            observation = await self.tools.execute(run, action)
            validation = self.validator.validate(action, observation)

            self._add_trace(
                run,
                type="observation",
                title="工具返回 Observation",
                summary=observation["summary"],
                status=_observation_status(observation),
                stepId=action.get("stepId"),
                toolName=action["toolName"],
                data=copy.deepcopy(observation["data"]),
            )

            self._add_trace(
                run,
                type="validation",
                title="Observation 校验通过" if validation["valid"] else "Observation 校验失败",
                summary=validation["summary"],
                status="success" if validation["valid"] else "error",
                stepId=action.get("stepId"),
                toolName=action["toolName"],
                data={"code": validation["code"]},
            )

            if not validation["valid"]:
                raise RuntimeError(validation["summary"])

            run["observations"].append(observation)
            self._update_verification(run, action, observation)

            pending = run["pendingApproval"]
            if pending is not None and pending["action"]["id"] == action["id"]:
                run["pendingApproval"] = None

            for step_id in action.get("completesStepIds") or []:
                self._complete_step(run, step_id)

            if source == "replay":
                run["playbookCursor"] += 1
        except Exception as error:
            run["usage"]["recoveryCount"] += 1
            message = str(error) or "工具执行失败。"

            failure: ExecutionFailure = {
                "id": str(uuid4()),
                "actionId": action["id"],
                "toolName": action["toolName"],
                "message": message,
                "createdAt": _utc_now(),
            }
            if "stepId" in action:
                failure["stepId"] = action["stepId"]
            run["failures"].append(failure)

            pending = run["pendingApproval"]
            if pending is not None and pending["action"]["id"] == action["id"]:
                run["pendingApproval"] = None

            can_recover = run["mode"] == "ai" and run["usage"]["recoveryCount"] <= 2
            self._add_trace(
                run,
                type="recovery",
                title="工具执行失败，交回模型重新决策" if can_recover else "工具结果需要人工处理",
                summary=message,
                status="error",
                stepId=action.get("stepId"),
                toolName=action["toolName"],
            )

            if can_recover:
                step = self._find_step(run, action.get("stepId"))
                if step is not None and step["status"] == "running":
                    step["status"] = "pending"
                return

            self._finish(run, "human_handoff", message)

    def _apply_replan(self, run: AgentRun, decision: ReplanTemplate) -> None:
        run["plan"]["version"] += 1

        for step_id in decision.get("cancelStepIds") or []:
            step = self._find_step(run, step_id)
            if step is not None and step["status"] != "completed":
                step["status"] = "cancelled"

        new_steps: list[PlanStep] = [
            {
                **copy.deepcopy(step),
                "status": "pending",
                "createdInVersion": run["plan"]["version"],
            }
            for step in decision["newSteps"]
        ]
        run["plan"]["steps"].extend(new_steps)

        self._add_trace(
            run,
            type="plan",
            title=f"更新任务计划：Plan v{run['plan']['version']}",
            summary=decision["reason"],
            status="warning",
            data={
                "addedSteps": copy.deepcopy(new_steps),
                "cancelledStepIds": list(decision.get("cancelStepIds") or []),
                "evidenceIds": list(decision.get("evidenceIds") or []),
            },
        )

    def _record_provider_result(self, run: AgentRun, result: ProviderResult) -> None:
        if result["source"] != "ai":
            return
        if "latencyMs" not in result and "usage" not in result:
            return

        run["model"] = result["model"]
        run["usage"]["modelCalls"] += 1
        usage = result.get("usage")
        if usage:
            run["usage"]["promptTokens"] += usage.get("promptTokens", 0)
            run["usage"]["completionTokens"] += usage.get("completionTokens", 0)
        run["usage"]["modelLatencyMs"] += result.get("latencyMs", 0)

    async def _complete(self, run: AgentRun, summary: str) -> None:
        scenario = get_scenario(run["scenarioId"])
        changes = await self.workspaces.get_changes(run["id"])
        self._sync_changes(run, changes)

        remaining_issues: list[str] = []
        unfinished = [
            step
            for step in run["plan"]["steps"]
            if step["status"] in {"pending", "running"}
        ]
        if unfinished:
            remaining_issues.append(f"仍有 {len(unfinished)} 个计划步骤未完成。")

        expected = scenario["expected"]
        for rel_path in expected.get("changedPaths") or []:
            if rel_path not in changes["changedPaths"]:
                remaining_issues.append(f"缺少预期修改：{rel_path}")

        for rel_path in expected.get("deletedPaths") or []:
            if rel_path not in changes["deletedPaths"]:
                remaining_issues.append(f"目标文件尚未删除：{rel_path}")

        if expected.get("requireTests") and run["verification"]["testsPassed"] is not True:
            remaining_issues.append("测试尚未通过。")

        if expected.get("requireTypecheck") and run["verification"]["typecheckPassed"] is not True:
            remaining_issues.append("类型检查尚未通过。")

        require_plan_version = expected.get("requirePlanVersion")
        if require_plan_version and run["plan"]["version"] < require_plan_version:
            remaining_issues.append(f"当前任务需要根据失败证据更新到 Plan v{require_plan_version}。")

        if remaining_issues:
            self._finish(
                run,
                "human_handoff",
                " ".join(remaining_issues),
                summary,
                remaining_issues,
            )
            return

        run["plan"]["status"] = "completed"
        self._finish(run, "completed", "全部完成条件已经满足。", summary, [])

    def _check_budgets(self, run: AgentRun) -> str | None:
        usage = run["usage"]
        limits = run["limits"]

        if usage["iterations"] >= limits["maxIterations"]:
            return "达到最大迭代次数。"
        if usage["toolCalls"] >= limits["maxToolCalls"]:
            return "达到最大工具调用次数。"
        if usage["filesChanged"] > limits["maxFilesChanged"]:
            return "修改文件数量超过预算。"

        started_at = run.get("startedAt")
        if started_at:
            elapsed_ms = (datetime.now(timezone.utc) - _parse_iso(started_at)).total_seconds() * 1000
            execution_duration_ms = elapsed_ms - usage.get("approvalWaitMs", 0)
            if execution_duration_ms > limits["maxDurationMs"]:
                return "Agent Run 执行时间超过预算。"

        return None

    def _update_verification(
        self,
        run: AgentRun,
        action: ToolAction,
        observation: ToolObservation,
    ) -> None:
        tool_name = action["toolName"]
        passed = observation["data"].get("passed")
        resolved_passed = passed if isinstance(passed, bool) else None

        if tool_name == "run_tests":
            run["verification"]["testsPassed"] = resolved_passed
        elif tool_name == "run_typecheck":
            run["verification"]["typecheckPassed"] = resolved_passed
        elif tool_name == "run_lint":
            run["verification"]["lintPassed"] = resolved_passed
        elif tool_name == "run_build":
            run["verification"]["buildPassed"] = resolved_passed

        if tool_name.startswith("run_"):
            run["verification"]["lastCommand"] = str(observation["data"].get("command", ""))

        if tool_name == "get_git_diff":
            self._sync_changes(
                run,
                {
                    "changedPaths": list(observation["data"].get("changedPaths", [])),
                    "deletedPaths": list(observation["data"].get("deletedPaths", [])),
                },
            )

    def _sync_changes(self, run: AgentRun, changes: dict[str, Any]) -> None:
        changed_paths = list(changes.get("changedPaths", []))
        deleted_paths = list(changes.get("deletedPaths", []))
        run["verification"]["changedPaths"] = changed_paths
        run["verification"]["deletedPaths"] = deleted_paths
        run["usage"]["filesChanged"] = len(set(changed_paths) | set(deleted_paths))

    def _mark_step_running(self, run: AgentRun, step_id: str | None) -> None:
        step = self._find_step(run, step_id)
        if step is not None and step["status"] == "pending":
            step["status"] = "running"

    def _complete_step(self, run: AgentRun, step_id: str) -> None:
        step = self._find_step(run, step_id)
        if step is not None:
            step["status"] = "completed"
            step["completedAt"] = _utc_now()

    def _get_approved_pending_action(self, run: AgentRun) -> ToolAction | None:
        pending = run["pendingApproval"]
        if not pending:
            return None
        action = pending["action"]
        if action["id"] not in run["approvedActionIds"]:
            return None
        return copy.deepcopy(action)

    def _find_step(self, run: AgentRun, step_id: str | None) -> PlanStep | None:
        if not step_id:
            return None
        for step in run["plan"]["steps"]:
            if step["id"] == step_id:
                return step
        return None

    def _finish(
        self,
        run: AgentRun,
        status: RunStatus,
        stop_reason: str,
        summary: str = "Agent Run 已停止。",
        remaining_issues: list[str] | None = None,
    ) -> None:
        issues = [stop_reason] if remaining_issues is None else remaining_issues
        run["status"] = status
        run["pendingApproval"] = None
        run["plan"]["status"] = "completed" if status == "completed" else "stopped"
        run["completedAt"] = _utc_now()
        run["stopReason"] = stop_reason

        report: FinalReport = {
            "status": status,
            "summary": summary,
            "completedCriteria": list(run["completionCriteria"]) if status == "completed" else [],
            "remainingIssues": list(issues),
            "changedPaths": list(run["verification"]["changedPaths"]),
            "deletedPaths": list(run["verification"]["deletedPaths"]),
            "verification": copy.deepcopy(run["verification"]),
            "stopReason": stop_reason,
        }
        run["report"] = report

        trace_status: Any = (
            "success"
            if status == "completed"
            else ("error" if status == "failed" else "warning")
        )
        self._add_trace(
            run,
            type="report",
            title="Agent Run 已完成" if status == "completed" else "Agent Run 已停止",
            summary=f"{summary} {stop_reason}",
            status=trace_status,
            data={"report": copy.deepcopy(report)},
        )

    def _add_trace(self, run: AgentRun, **event: Any) -> None:
        trace_event: TraceEvent = {
            "id": str(uuid4()),
            "createdAt": _utc_now(),
            **{key: value for key, value in event.items() if value is not None},
        }  # type: ignore[assignment]
        run["trace"].append(trace_event)


def _fingerprint_action(action: ToolAction) -> str:
    payload = f"{action['toolName']}:{json.dumps(action['arguments'], sort_keys=True, ensure_ascii=False)}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def _format_arguments(args: dict[str, Any]) -> str:
    if not args:
        return "本次调用不需要参数。"
    parts = [
        f"{key}={value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}"
        for key, value in args.items()
    ]
    return "，".join(parts)


def _observation_status(observation: ToolObservation) -> Any:
    if observation["toolName"].startswith("run_") and observation["data"].get("passed") is False:
        return "warning"
    return "success" if observation["ok"] else "error"
