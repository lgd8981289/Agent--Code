"""工具返回结果校验：只有可信 Observation 才允许进入 Agent Run State。"""

from __future__ import annotations

from app.agent.agent_types import ToolAction, ToolObservation, ValidationResult


class ResultValidatorService:
    """校验工具返回的 Observation 结构和业务语义。"""

    def validate(
        self,
        action: ToolAction,
        observation: ToolObservation,
    ) -> ValidationResult:
        data = observation.get("data")
        if not observation.get("ok") or not isinstance(data, dict):
            return _invalid("MALFORMED_RESULT", "工具没有返回完整 Observation。")

        tool_name = action["toolName"]

        if tool_name == "apply_patch" and data.get("changed") is not True:
            return _invalid("NO_FILE_CHANGE", "补丁执行后文件内容没有发生变化。")

        if tool_name == "delete_file" and data.get("deleted") is not True:
            return _invalid("DELETE_NOT_CONFIRMED", "工具没有确认目标文件已删除。")

        if tool_name == "get_git_diff":
            if not isinstance(data.get("changedPaths"), list) or not isinstance(
                data.get("deletedPaths"), list
            ):
                return _invalid("INVALID_DIFF", "Diff 缺少文件变化列表。")

        if tool_name.startswith("run_"):
            passed = data.get("passed")
            if not isinstance(passed, bool):
                return _invalid("INVALID_COMMAND_RESULT", "命令结果缺少 passed 字段。")

            return {
                "valid": True,
                "code": "COMMAND_PASSED" if passed else "COMMAND_FAILED",
                "summary": (
                    "命令返回结构有效，并且执行通过。"
                    if passed
                    else "命令返回结构有效；失败输出会作为后续修复证据。"
                ),
            }

        return {"valid": True, "code": "VALID", "summary": "工具结果校验通过。"}


def _invalid(code: str, summary: str) -> ValidationResult:
    return {"valid": False, "code": code, "summary": summary}
