"""Agent Run 内存存储与工作区状态持久化。"""

from __future__ import annotations

import copy
from datetime import datetime, timezone

from app.agent.agent_types import AgentRun
from app.agent.workspace_service import WorkspaceService


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class RunStoreService:
    """维护 AgentRun 内存索引，并同步写入对应工作区 .agent/run.json。"""

    def __init__(self, workspaces: WorkspaceService) -> None:
        self.workspaces = workspaces
        self._runs: dict[str, AgentRun] = {}

    def list(self) -> list[AgentRun]:
        """按创建时间倒序返回全部 AgentRun 深拷贝。"""

        ordered = sorted(
            self._runs.values(),
            key=lambda item: item["createdAt"],
            reverse=True,
        )
        return [copy.deepcopy(run) for run in ordered]

    def get(self, run_id: str) -> AgentRun:
        """获取指定 Run 的内部状态引用；不存在时抛出 ValueError。"""

        run = self._runs.get(run_id)
        if run is None:
            raise ValueError(f"Agent Run 不存在：{run_id}")
        return run

    async def save(self, run: AgentRun) -> None:
        """刷新更新时间、更新内存记录并持久化到独立工作区。"""

        run["updatedAt"] = _utc_now()
        self._runs[run["id"]] = run
        await self.workspaces.persist_run(run["id"], run)
