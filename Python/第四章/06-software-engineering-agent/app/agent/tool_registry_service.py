"""受限工具注册表与执行调度。"""

from __future__ import annotations

import copy
import json
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from app.agent.agent_types import (
    AgentRun,
    ToolAction,
    ToolDescriptor,
    ToolName,
    ToolObservation,
)
from app.agent.command_service import CommandService
from app.agent.workspace_service import WorkspaceService

TOOLS: list[ToolDescriptor] = [
    {"name": "list_files", "description": "列出工作区文件", "risk": "low"},
    {"name": "search_code", "description": "在工作区中搜索代码", "risk": "low"},
    {"name": "read_file", "description": "读取一个文本文件", "risk": "low"},
    {"name": "apply_patch", "description": "对文件执行唯一匹配替换", "risk": "low"},
    {"name": "delete_file", "description": "删除工作区文件", "risk": "high"},
    {"name": "install_dependency", "description": "安装白名单依赖", "risk": "high"},
    {"name": "run_tests", "description": "运行工作区测试", "risk": "low"},
    {"name": "run_typecheck", "description": "运行 Python 语法与类型注解检查", "risk": "low"},
    {"name": "run_lint", "description": "运行代码风格检查", "risk": "low"},
    {"name": "run_build", "description": "构建工作区代码", "risk": "low"},
    {"name": "get_git_diff", "description": "查看相对初始工作区的代码变化", "risk": "low"},
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class ToolRegistryService:
    """管理工具列表、风险等级以及标准化 Observation 转换。"""

    def __init__(
        self,
        workspaces: WorkspaceService,
        commands: CommandService,
    ) -> None:
        self.workspaces = workspaces
        self.commands = commands

    def list(self) -> list[ToolDescriptor]:
        """返回可供查询展示的工具目录副本。"""

        return [copy.deepcopy(item) for item in TOOLS]

    def requires_approval(self, tool_name: ToolName) -> bool:
        """判断指定工具是否属于高风险操作。"""

        for item in TOOLS:
            if item["name"] == tool_name:
                return item["risk"] == "high"
        return False

    async def execute(self, run: AgentRun, action: ToolAction) -> ToolObservation:
        """执行工具调用，并包装成 Runtime 统一使用的 Observation。"""

        data = await self._execute_tool(run, action)
        return {
            "id": str(uuid4()),
            "actionId": action["id"],
            "toolName": action["toolName"],
            "ok": True,
            "summary": _summarize(action["toolName"], data),
            "data": data,
            "evidenceKey": (
                f"{action['toolName']}:{_stable_stringify(action['arguments'])}:{run['usage']['toolCalls']}"
            ),
            "createdAt": _utc_now(),
        }

    async def _execute_tool(
        self,
        run: AgentRun,
        action: ToolAction,
    ) -> dict[str, Any]:
        args = action["arguments"]
        tool_name = action["toolName"]

        if tool_name == "list_files":
            files = await self.workspaces.list_files(run["id"])
            return {"files": files, "count": len(files)}

        if tool_name == "search_code":
            query = _require_string(args.get("query"), "query")
            matches = await self.workspaces.search(run["id"], query)
            return {"query": query, "matches": matches, "count": len(matches)}

        if tool_name == "read_file":
            rel_path = _require_string(args.get("path"), "path")
            content = await self.workspaces.read(run["id"], rel_path)
            run["usage"]["filesRead"] += 1
            return {
                "path": rel_path,
                "content": content,
                "lineCount": len(content.split("\n")),
            }

        if tool_name == "apply_patch":
            rel_path = _require_string(args.get("path"), "path")
            replacements = args.get("replacements")
            if not isinstance(replacements, list):
                raise ValueError("replacements 必须是数组。")
            result = await self.workspaces.apply_replacements(
                run["id"],
                rel_path,
                replacements,
            )
            return {"path": rel_path, **result}

        if tool_name == "delete_file":
            rel_path = _require_string(args.get("path"), "path")
            await self.workspaces.delete(run["id"], rel_path)
            return {"path": rel_path, "deleted": True}

        if tool_name == "install_dependency":
            raise ValueError("当前课程案例只演示依赖安装审批，不执行真实网络安装。")

        if tool_name == "run_tests":
            return dict(await self.commands.run_tests(run["id"]))

        if tool_name == "run_typecheck":
            return dict(await self.commands.run_typecheck(run["id"]))

        if tool_name == "run_lint":
            return dict(await self.commands.run_lint(run["id"]))

        if tool_name == "run_build":
            return dict(await self.commands.run_build(run["id"]))

        if tool_name == "get_git_diff":
            return await self.workspaces.get_changes(run["id"])

        raise ValueError(f"不允许执行工具：{tool_name}")


def _require_string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} 必须是非空字符串。")
    return value


def _summarize(tool_name: ToolName, data: dict[str, Any]) -> str:
    if tool_name in {"run_tests", "run_typecheck", "run_lint", "run_build"}:
        status_text = "通过" if data.get("passed") else "未通过"
        return f"{tool_name} {status_text}，耗时 {data.get('durationMs')}ms。"
    if tool_name == "read_file":
        return f"已读取 {data.get('path')}。"
    if tool_name == "search_code":
        return f"找到 {data.get('count')} 条代码匹配。"
    if tool_name == "list_files":
        return f"工作区包含 {data.get('count')} 个文件。"
    if tool_name == "apply_patch":
        return f"已修改 {data.get('path')}。"
    if tool_name == "delete_file":
        return f"已删除 {data.get('path')}。"
    if tool_name == "get_git_diff":
        changed = len(data.get("changedPaths", []))
        deleted = len(data.get("deletedPaths", []))
        return f"Diff 包含 {changed} 个修改文件和 {deleted} 个删除文件。"
    return f"{tool_name} 执行完成。"


def _stable_stringify(value: Any) -> str:
    if isinstance(value, list):
        return "[" + ",".join(_stable_stringify(item) for item in value) + "]"
    if isinstance(value, dict):
        items = sorted(value.items(), key=lambda pair: str(pair[0]))
        return "{" + ",".join(f"{k}:{_stable_stringify(v)}" for k, v in items) + "}"
    return json.dumps(value, ensure_ascii=False)
