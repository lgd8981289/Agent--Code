"""决策边界校验：在进入 Runtime 执行前检查工具、参数、步骤与权限边界。"""

from __future__ import annotations

from typing import Any

from app.agent.agent_types import (
    AgentDecision,
    AgentRun,
    ReplanTemplate,
    ToolAction,
    ToolName,
)
from app.agent.scenarios import get_scenario

TOOL_NAMES: tuple[ToolName, ...] = (
    "list_files",
    "search_code",
    "read_file",
    "apply_patch",
    "delete_file",
    "run_tests",
    "run_typecheck",
    "run_lint",
    "run_build",
    "get_git_diff",
)


class DecisionValidatorService:
    """对模型或 Replay 返回的 Action / Replan / Final 进行强制边界校验。"""

    def validate(self, run: AgentRun, decision: AgentDecision) -> None:
        decision_type = decision.get("type")
        if decision_type == "action":
            self._validate_action(run, decision["action"])  # type: ignore[index]
            return

        if decision_type == "replan":
            self._validate_replan(run, decision)  # type: ignore[arg-type]
            return

        summary = decision.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            raise ValueError("Final summary 不能为空。")

    def _validate_action(self, run: AgentRun, action: ToolAction) -> None:
        tool_name = action.get("toolName")
        if tool_name not in TOOL_NAMES:
            raise ValueError(f"模型提出了未开放的工具：{tool_name}")

        reasoning = action.get("reasoning")
        if not isinstance(reasoning, str) or not reasoning.strip():
            raise ValueError("Action reasoning 不能为空。")

        step_ids = {step["id"] for step in run["plan"]["steps"]}
        step_id = action.get("stepId")
        if step_id and step_id not in step_ids:
            raise ValueError(f"Action 引用了不存在的步骤：{step_id}")

        for complete_id in action.get("completesStepIds") or []:
            if complete_id not in step_ids:
                raise ValueError(f"Action 准备完成不存在的步骤：{complete_id}")

        scenario = get_scenario(run["scenarioId"])
        args = action.get("arguments")
        if not isinstance(args, dict):
            raise ValueError("Action arguments 必须是对象。")

        if tool_name == "search_code":
            _require_string(args.get("query"), "query")

        if tool_name == "read_file":
            _require_string(args.get("path"), "path")

        if tool_name == "apply_patch":
            rel_path = _require_string(args.get("path"), "path")
            if rel_path not in scenario["workspacePolicy"]["writablePaths"]:
                raise ValueError(f"当前场景不允许修改文件：{rel_path}")

            replacements = args.get("replacements")
            if not isinstance(replacements, list) or len(replacements) == 0 or len(replacements) > 6:
                raise ValueError("apply_patch 的 replacements 数量必须在 1 到 6 之间。")

            for item in replacements:
                if not isinstance(item, dict):
                    raise ValueError("replacement 必须是对象。")
                _require_string(item.get("search"), "replacement.search")
                if not isinstance(item.get("replacement"), str):
                    raise ValueError("replacement.replacement 必须是字符串。")

        if tool_name == "delete_file":
            rel_path = _require_string(args.get("path"), "path")
            if rel_path not in scenario["workspacePolicy"]["deletablePaths"]:
                raise ValueError(f"当前场景不允许删除文件：{rel_path}")

        if tool_name.startswith("run_") or tool_name in {"get_git_diff", "list_files"}:
            if len(args) > 0:
                raise ValueError(f"{tool_name} 不接收参数。")

    def _validate_replan(self, run: AgentRun, decision: ReplanTemplate) -> None:
        reason = decision.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("Replan reason 不能为空。")

        new_steps = decision.get("newSteps") or []
        if not new_steps or len(new_steps) > 3:
            raise ValueError("一次 Replan 必须新增 1 到 3 个步骤。")

        evidence_ids = decision.get("evidenceIds") or []
        if not evidence_ids:
            raise ValueError("Replan 必须引用触发调整的证据。")

        observation_ids = {item["id"] for item in run["observations"]}
        failure_ids = {item["id"] for item in run["failures"]}
        for evidence_id in evidence_ids:
            if evidence_id not in observation_ids and evidence_id not in failure_ids:
                raise ValueError(f"Replan 引用了不存在的证据：{evidence_id}")

        existing_ids = {step["id"] for step in run["plan"]["steps"]}
        new_ids: set[str] = set()

        for step in new_steps:
            step_id = step.get("id")
            title = step.get("title")
            description = step.get("description")
            if (
                not isinstance(step_id, str)
                or not step_id.strip()
                or not isinstance(title, str)
                or not title.strip()
                or not isinstance(description, str)
                or not description.strip()
            ):
                raise ValueError("Replan 新步骤缺少 id、title 或 description。")

            if step_id in existing_ids or step_id in new_ids:
                raise ValueError(f"Replan 步骤 ID 重复：{step_id}")

            new_ids.add(step_id)


def _require_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 必须是非空字符串。")
    return value
