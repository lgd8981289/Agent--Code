"""DeepSeek 决策 Provider：动态请求、有限重试与结构化 JSON 决策解析。"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from typing import Any, cast
from uuid import uuid4

import httpx

from app.agent.agent_context_service import AgentContextService
from app.agent.agent_types import (
    AgentDecision,
    AgentRun,
    PlanStepInput,
    ProviderResult,
    ToolAction,
    ToolName,
)

DEFAULT_API_URL = "https://api.deepseek.com/chat/completions"
DEFAULT_MODEL = "deepseek-v4-flash"
MAX_ATTEMPTS = 3
RETRY_BASE_DELAY_MS = 300
REQUEST_TIMEOUT_SECONDS = 60.0

SYSTEM_PROMPT = """你是一个在受控 Runtime 中工作的软件开发 Agent。

你的职责是根据自然语言需求、当前 Plan 和工具 Observation，每轮只提出一个决策。真正的文件读写、命令执行、预算、审批和完成校验都由 Runtime 负责。

必须遵守：
1. 修改代码以前先读取相关文件，不能猜测文件内容。
2. 只能使用上下文 tools 中列出的工具，不能提出 shell 命令或任意网络请求。
3. apply_patch 的 search 必须完整复制 read_file 返回的唯一原文。
4. 不得修改测试文件，不得越过 workspacePolicy 的可写和可删除路径。
5. 测试失败是 Observation，不等于工具执行失败。根据失败信息继续分析。
6. overdue-boundary 场景第一次测试失败后，必须先返回 replan，并在 evidenceIds 中引用失败 Observation 的 id。
7. 只有计划步骤、代码修改、测试、类型检查和 Diff 都满足完成条件时，才能返回 final。
8. reasoning 只写一句可审计的决策依据，不输出内部思维过程。

只返回一个 JSON 对象，不要 Markdown。允许三种结构：

Action：
{"type":"action","toolName":"read_file","arguments":{"path":"src/tasks/overdue.py"},"stepId":"步骤ID","reasoning":"为什么现在调用它","completesStepIds":[]}

Replan：
{"type":"replan","reason":"新证据为什么推翻或补充原计划","evidenceIds":["Observation ID"],"cancelStepIds":[],"newSteps":[{"id":"新步骤ID","title":"标题","description":"做什么","dependsOn":["已有步骤ID"]}]}

Final：
{"type":"final","summary":"本次修改和验证结果"}"""


class ProviderRequestError(RuntimeError):
    """封装带有可重试标记的模型请求异常。"""

    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


class DeepSeekProviderService:
    """调用 DeepSeek Chat Completions 生成结构化软件工程决策。"""

    def __init__(
        self,
        context: AgentContextService,
        transport: httpx.AsyncBaseTransport | None = None,
        retry_base_delay_ms: int = RETRY_BASE_DELAY_MS,
    ) -> None:
        self.context = context
        self.transport = transport
        self.retry_base_delay_ms = retry_base_delay_ms

    def is_available(self) -> bool:
        return bool(os.environ.get("DEEPSEEK_API_KEY", "").strip())

    def model(self) -> str:
        configured = os.environ.get("DEEPSEEK_MODEL", "").strip()
        return configured or DEFAULT_MODEL

    async def next(self, run: AgentRun) -> ProviderResult:
        api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if not api_key:
            raise ValueError("AI 模式需要 DEEPSEEK_API_KEY；未配置时请使用 Replay 模式。")

        started_at = time.perf_counter()
        last_error: Exception | None = None

        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                body = await self._request(api_key, run)
                choices = body.get("choices") or []
                message = choices[0].get("message") if choices and isinstance(choices[0], dict) else None
                content = message.get("content") if isinstance(message, dict) else None

                if not isinstance(content, str) or not content.strip():
                    raise ProviderRequestError("DeepSeek 模型没有返回有效决策。", retryable=True)

                usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}
                return {
                    "decision": parse_decision(content),
                    "source": "ai",
                    "model": self.model(),
                    "latencyMs": round((time.perf_counter() - started_at) * 1000),
                    "usage": {
                        "promptTokens": int(usage.get("prompt_tokens") or 0),
                        "completionTokens": int(usage.get("completion_tokens") or 0),
                        "totalTokens": int(usage.get("total_tokens") or 0),
                    },
                }
            except Exception as error:
                last_error = error
                retryable = isinstance(error, ProviderRequestError) and error.retryable
                if not retryable or attempt == MAX_ATTEMPTS:
                    raise
                delay_seconds = (self.retry_base_delay_ms * (2 ** (attempt - 1))) / 1000.0
                await asyncio.sleep(delay_seconds)

        raise last_error or RuntimeError("DeepSeek 模型调用失败。")

    async def _request(self, api_key: str, run: AgentRun) -> dict[str, Any]:
        api_url = os.environ.get("DEEPSEEK_API_URL", "").strip() or DEFAULT_API_URL
        payload = {
            "model": self.model(),
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": self.context.build(run)},
            ],
            "response_format": {"type": "json_object"},
            "thinking": {"type": "enabled"},
            "reasoning_effort": "high",
            "max_tokens": 4096,
            "stream": False,
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(
                timeout=REQUEST_TIMEOUT_SECONDS,
                transport=self.transport,
            ) as client:
                response = await client.post(api_url, headers=headers, json=payload)
        except httpx.HTTPError as error:
            raise ProviderRequestError(f"DeepSeek 网络请求失败：{error}", retryable=True) from error

        try:
            body = response.json()
        except ValueError as error:
            raise ProviderRequestError(
                f"DeepSeek 返回了无法解析的响应：HTTP {response.status_code}",
                retryable=response.status_code == 429 or response.status_code >= 500,
            ) from error

        if response.is_error:
            error_info = body.get("error") if isinstance(body, dict) else None
            error_message = (
                error_info.get("message")
                if isinstance(error_info, dict) and error_info.get("message")
                else json.dumps(body, ensure_ascii=False)
            )
            raise ProviderRequestError(
                f"DeepSeek 模型调用失败：{response.status_code} {error_message}",
                retryable=response.status_code in {408, 429} or response.status_code >= 500,
            )

        if not isinstance(body, dict):
            raise ProviderRequestError("DeepSeek 返回了非对象响应。", retryable=False)

        return body


def parse_decision(content: str) -> AgentDecision:
    """清理模型输出并解析成强类型 AgentDecision。"""

    normalized = content.strip()
    normalized = re.sub(r"^```(?:json)?\s*", "", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"\s*```$", "", normalized)

    try:
        value = json.loads(normalized)
    except ValueError as error:
        raise ValueError(f"模型没有返回合法 JSON：{content[:500]}") from error

    if not isinstance(value, dict):
        raise ValueError(f"模型没有返回合法 JSON 对象：{content[:500]}")

    decision_type = value.get("type")

    if decision_type == "action":
        action: ToolAction = {
            "id": str(uuid4()),
            "toolName": cast(ToolName, value.get("toolName")),
            "arguments": _as_record(value.get("arguments")),
            "reasoning": _as_string(value.get("reasoning"), "reasoning"),
        }
        step_id = _as_optional_string(value.get("stepId"))
        if step_id is not None:
            action["stepId"] = step_id
        completes = _as_optional_string_array(value.get("completesStepIds"))
        if completes is not None:
            action["completesStepIds"] = completes
        return {"type": "action", "action": action}

    if decision_type == "replan":
        raw_steps = value.get("newSteps")
        new_steps: list[PlanStepInput] = []
        if isinstance(raw_steps, list):
            for item in raw_steps:
                if not isinstance(item, dict):
                    continue
                depends_on = _as_optional_string_array(item.get("dependsOn")) or []
                new_steps.append(
                    {
                        "id": str(item.get("id") or ""),
                        "title": str(item.get("title") or ""),
                        "description": str(item.get("description") or ""),
                        "dependsOn": depends_on,
                    }
                )
        replan: dict[str, Any] = {
            "type": "replan",
            "reason": _as_string(value.get("reason"), "reason"),
            "newSteps": new_steps,
        }
        evidence_ids = _as_optional_string_array(value.get("evidenceIds"))
        if evidence_ids is not None:
            replan["evidenceIds"] = evidence_ids
        cancel_step_ids = _as_optional_string_array(value.get("cancelStepIds"))
        if cancel_step_ids is not None:
            replan["cancelStepIds"] = cancel_step_ids
        return cast(AgentDecision, replan)

    if decision_type == "final":
        return {"type": "final", "summary": _as_string(value.get("summary"), "summary")}

    raise ValueError(f"模型返回了未知决策类型：{decision_type}")


def _as_record(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"模型决策缺少 {field}。")
    return value.strip()


def _as_optional_string(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _as_optional_string_array(value: Any) -> list[str] | None:
    if not isinstance(value, list):
        return None
    return [item for item in value if isinstance(item, str)]
