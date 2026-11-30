"""构造发送给模型的受控上下文。"""

from __future__ import annotations

import json
from typing import Any

from app.agent.agent_types import AgentRun
from app.agent.scenarios import get_scenario

MAX_OBSERVATION_STRING_CHARS = 10_000

TOOL_GUIDE: list[dict[str, Any]] = [
    {"name": "list_files", "arguments": {}, "purpose": "列出隔离工作区文件"},
    {"name": "search_code", "arguments": {"query": "搜索词"}, "purpose": "搜索代码引用"},
    {"name": "read_file", "arguments": {"path": "相对路径"}, "purpose": "读取一个文本文件"},
    {
        "name": "apply_patch",
        "arguments": {
            "path": "相对路径",
            "replacements": [
                {
                    "search": "文件中唯一存在的原文",
                    "replacement": "替换后的完整内容",
                }
            ],
        },
        "purpose": "使用唯一字符串匹配修改文件；必须先 read_file",
    },
    {"name": "delete_file", "arguments": {"path": "相对路径"}, "purpose": "删除文件，会触发人工审批"},
    {"name": "run_tests", "arguments": {}, "purpose": "运行测试，失败结果也是有效 Observation"},
    {"name": "run_typecheck", "arguments": {}, "purpose": "运行 Python 语法、导入与类型注解检查"},
    {"name": "run_lint", "arguments": {}, "purpose": "运行代码风格检查"},
    {"name": "run_build", "arguments": {}, "purpose": "构建项目"},
    {"name": "get_git_diff", "arguments": {}, "purpose": "读取相对初始代码的 Diff 和文件变化"},
]


class AgentContextService:
    """将 Runtime 状态整理成模型每一轮都能读懂的受控上下文。"""

    def build(self, run: AgentRun) -> str:
        scenario = get_scenario(run["scenarioId"])

        payload = {
            "task": {
                "title": run["title"],
                "requirement": run["requirement"],
                "completionCriteria": run["completionCriteria"],
                "category": scenario["category"],
            },
            "workspacePolicy": scenario["workspacePolicy"],
            "plan": run["plan"],
            "budget": {"limits": run["limits"], "usage": run["usage"]},
            "verification": run["verification"],
            "tools": TOOL_GUIDE,
            "observations": [
                {
                    "id": item["id"],
                    "toolName": item["toolName"],
                    "summary": item["summary"],
                    "data": _clip_strings(item["data"]),
                }
                for item in run["observations"][-14:]
            ],
            "failures": run["failures"][-5:],
            "recentActions": [
                {
                    "type": item["type"],
                    "summary": item["summary"],
                    "toolName": item.get("toolName"),
                    "data": _clip_strings(item.get("data", {})),
                }
                for item in [
                    event
                    for event in run["trace"]
                    if event["type"] in {"decision", "recovery"}
                ][-8:]
            ],
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)


def _clip_strings(value: Any) -> Any:
    if isinstance(value, str):
        if len(value) > MAX_OBSERVATION_STRING_CHARS:
            return f"{value[:MAX_OBSERVATION_STRING_CHARS]}\n...内容已截断"
        return value
    if isinstance(value, list):
        return [_clip_strings(item) for item in value]
    if isinstance(value, dict):
        return {key: _clip_strings(item) for key, item in value.items()}
    return value
