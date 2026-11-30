"""AI / Replay Provider 统一路由与能力探测。"""

from __future__ import annotations

from typing import Any

from app.agent.agent_types import AgentRun, ProviderResult, RunMode
from app.agent.deepseek_provider_service import DeepSeekProviderService
from app.agent.replay_provider_service import ReplayProviderService


class AgentProviderService:
    """根据 Run 模式分发到 DeepSeek AI 或 Replay 轨迹。"""

    def __init__(
        self,
        replay: ReplayProviderService,
        deepseek: DeepSeekProviderService,
    ) -> None:
        self.replay = replay
        self.deepseek = deepseek

    async def next(self, run: AgentRun) -> ProviderResult:
        if run["mode"] == "ai":
            return await self.deepseek.next(run)
        return await self.replay.next(run)

    def assert_available(self, mode: RunMode) -> None:
        if mode == "ai" and not self.deepseek.is_available():
            raise ValueError("AI 模式需要 DEEPSEEK_API_KEY；未配置时请使用 Replay 模式。")

    def capabilities(self) -> dict[str, Any]:
        return {
            "ai": {
                "available": self.deepseek.is_available(),
                "provider": "DeepSeek 开放平台",
                "model": self.deepseek.model(),
            },
            "replay": {"available": True},
        }
