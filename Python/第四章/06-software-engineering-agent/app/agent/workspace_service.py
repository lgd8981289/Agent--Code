"""隔离工作区管理：复制代码快照、限制路径边界、应用补丁和计算 Diff。"""

from __future__ import annotations

import difflib
import json
import shutil
from pathlib import Path
from typing import Any

from app.agent.agent_types import ScenarioDefinition

IGNORED_DIRS = {
    ".agent",
    "__pycache__",
    ".venv",
    "node_modules",
    "dist",
    ".pytest_cache",
}
IGNORED_FILES = {".DS_Store"}
SEARCHABLE_SUFFIXES = {".py", ".json", ".toml", ".txt"}
MAX_READ_BYTES = 100_000
MAX_SEARCH_MATCHES = 80
MAX_DIFF_CHARS = 50_000


def _ignore_copy_entries(_directory: str, names: list[str]) -> set[str]:
    return {
        name
        for name in names
        if name in IGNORED_DIRS or name in IGNORED_FILES or name.endswith(".pyc")
    }


class WorkspaceService:
    """为每次 Agent Run 管理独立且可丢弃的代码工作区。"""

    def __init__(self, project_root: Path | None = None) -> None:
        self.project_root = (
            project_root.resolve()
            if project_root is not None
            else Path(__file__).resolve().parents[2]
        )
        self.fixtures_root = self.project_root / "fixtures" / "task_service"
        self.workspaces_root = self.project_root / "workspaces"

    async def create(self, run_id: str, scenario: ScenarioDefinition) -> None:
        """根据 run_id 创建独立工作区，复制基础项目和场景 Overlay，并保存原始快照。"""

        workspace = self.get_workspace_path(run_id)
        if workspace.exists():
            shutil.rmtree(workspace)

        workspace.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            self.fixtures_root / "base",
            workspace,
            dirs_exist_ok=True,
            ignore=_ignore_copy_entries,
        )

        overlay = scenario.get("overlay")
        if overlay:
            overlay_dir = self.fixtures_root / "overlays" / overlay
            if not overlay_dir.is_dir():
                raise ValueError(f"场景 Overlay 不存在：{overlay}")
            shutil.copytree(
                overlay_dir,
                workspace,
                dirs_exist_ok=True,
                ignore=_ignore_copy_entries,
            )

        snapshot = await self._capture_snapshot(run_id)
        agent_dir = workspace / ".agent"
        agent_dir.mkdir(parents=True, exist_ok=True)
        (agent_dir / "original.json").write_text(
            json.dumps(snapshot, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def get_workspace_path(self, run_id: str) -> Path:
        """计算并返回本次运行对应的工作区根目录。"""

        if not run_id or run_id in {".", ".."} or Path(run_id).is_absolute():
            raise ValueError("检测到越过工作区边界的文件路径。")

        root = self.workspaces_root.resolve()
        workspace = (root / run_id).resolve()
        self._assert_inside(root, workspace)
        if workspace == root:
            raise ValueError("检测到越过工作区边界的文件路径。")
        return workspace

    def resolve_safe_path(self, run_id: str, input_path: str) -> Path:
        """校验路径为工作区内相对路径并解析为安全绝对路径。"""

        if not isinstance(input_path, str) or not input_path or Path(input_path).is_absolute():
            raise ValueError("文件路径必须是工作区内的相对路径。")

        workspace = self.get_workspace_path(run_id)
        target = (workspace / input_path).resolve()
        self._assert_inside(workspace, target)
        return target

    async def list_files(self, run_id: str) -> list[str]:
        """列出当前工作区中的全部业务和测试文件。"""

        workspace = self.get_workspace_path(run_id)
        return self._walk(workspace, workspace)

    async def read(self, run_id: str, input_path: str) -> str:
        """读取工作区内的文本文件。"""

        target = self.resolve_safe_path(run_id, input_path)
        if not target.exists():
            raise ValueError(f"{input_path} 不存在。")
        if not target.is_file():
            raise ValueError(f"{input_path} 不是文件。")
        if target.stat().st_size > MAX_READ_BYTES:
            raise ValueError(f"{input_path} 超过单次读取大小限制。")
        return target.read_text(encoding="utf-8")

    async def search(self, run_id: str, query: str) -> list[dict[str, Any]]:
        """在当前工作区中不区分大小写地搜索代码匹配行。"""

        if not query.strip():
            raise ValueError("搜索关键词不能为空。")

        normalized_query = query.lower()
        files = await self.list_files(run_id)
        matches: list[dict[str, Any]] = []

        for rel_path in files:
            if Path(rel_path).suffix.lower() not in SEARCHABLE_SUFFIXES:
                continue

            content = await self.read(run_id, rel_path)
            for line_number, line in enumerate(content.splitlines(), start=1):
                if normalized_query in line.lower():
                    matches.append(
                        {
                            "path": rel_path,
                            "line": line_number,
                            "content": line.strip(),
                        }
                    )
                    if len(matches) >= MAX_SEARCH_MATCHES:
                        return matches

        return matches

    async def apply_replacements(
        self,
        run_id: str,
        input_path: str,
        replacements: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """按唯一字符串匹配依次替换文件内容。"""

        if not isinstance(replacements, list) or len(replacements) == 0:
            raise ValueError("apply_patch 至少需要一条 replacement。")

        target = self.resolve_safe_path(run_id, input_path)
        original_content = await self.read(run_id, input_path)
        content = original_content
        replacements_applied = 0

        for item in replacements:
            search_text = item.get("search")
            replacement_text = item.get("replacement")

            if not isinstance(search_text, str) or not search_text:
                raise ValueError("replacement.search 不能为空。")
            if not isinstance(replacement_text, str):
                raise ValueError("replacement.replacement 必须是字符串。")

            first_index = content.find(search_text)
            last_index = content.rfind(search_text)

            if first_index == -1:
                raise ValueError(f"{input_path} 中没有找到待替换内容。")
            if first_index != last_index:
                raise ValueError(f"{input_path} 中待替换内容不唯一，拒绝修改。")

            content = content.replace(search_text, replacement_text, 1)
            replacements_applied += 1

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return {
            "changed": content != original_content and replacements_applied > 0,
            "replacementsApplied": replacements_applied,
        }

    async def delete(self, run_id: str, input_path: str) -> None:
        """删除工作区内的指定文件。"""

        target = self.resolve_safe_path(run_id, input_path)
        if not target.exists():
            raise ValueError(f"{input_path} 不存在。")
        if not target.is_file():
            raise ValueError(f"{input_path} 不是可删除文件。")
        target.unlink()

    async def get_changes(self, run_id: str) -> dict[str, Any]:
        """对比原始快照与当前文件，返回变化路径及 Unified Diff。"""

        original = await self._read_snapshot(run_id)
        current = await self._capture_snapshot(run_id)
        original_files = original["files"]
        current_files = current["files"]
        all_paths = sorted(set(original_files.keys()) | set(current_files.keys()))

        changed_paths: list[str] = []
        deleted_paths: list[str] = []
        patches: list[str] = []

        for rel_path in all_paths:
            before = original_files.get(rel_path)
            after = current_files.get(rel_path)

            if before == after:
                continue

            if after is None:
                deleted_paths.append(rel_path)
            else:
                changed_paths.append(rel_path)

            diff_lines = list(
                difflib.unified_diff(
                    (before or "").splitlines(),
                    (after or "").splitlines(),
                    fromfile=f"a/{rel_path}",
                    tofile=f"b/{rel_path}",
                    n=3,
                    lineterm="",
                )
            )
            if diff_lines:
                patches.append("\n".join(diff_lines))

        return {
            "changedPaths": changed_paths,
            "deletedPaths": deleted_paths,
            "patch": "\n".join(patches)[:MAX_DIFF_CHARS],
        }

    async def persist_run(self, run_id: str, state: Any) -> None:
        """将完整 Run State 持久化到工作区 .agent/run.json。"""

        target = self.resolve_safe_path(run_id, ".agent/run.json")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    async def _capture_snapshot(self, run_id: str) -> dict[str, dict[str, str]]:
        files = await self.list_files(run_id)
        snapshot: dict[str, str] = {}
        for rel_path in files:
            snapshot[rel_path] = await self.read(run_id, rel_path)
        return {"files": snapshot}

    async def _read_snapshot(self, run_id: str) -> dict[str, dict[str, str]]:
        target = self.resolve_safe_path(run_id, ".agent/original.json")
        return json.loads(target.read_text(encoding="utf-8"))

    def _walk(self, root: Path, current: Path) -> list[str]:
        result: list[str] = []
        for entry in current.iterdir():
            if entry.name in IGNORED_DIRS or entry.name in IGNORED_FILES:
                continue
            if entry.is_dir():
                result.extend(self._walk(root, entry))
            elif entry.is_file() and not entry.name.endswith(".pyc"):
                result.append(entry.relative_to(root).as_posix())
        return sorted(result)

    def _assert_inside(self, root: Path, target: Path) -> None:
        if target != root and not target.is_relative_to(root):
            raise ValueError("检测到越过工作区边界的文件路径。")
