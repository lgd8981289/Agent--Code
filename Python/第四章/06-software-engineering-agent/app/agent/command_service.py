"""在隔离工作区中执行测试、类型注解检查、Lint 和构建命令。"""

from __future__ import annotations

import asyncio
import os
import re
import sys
import time
from pathlib import Path

from app.agent.agent_types import CommandResult
from app.agent.workspace_service import WorkspaceService

MAX_OUTPUT_CHARS = 12_000
COMMAND_TIMEOUT_SECONDS = 20.0

TYPECHECK_SCRIPT = """
import importlib
import inspect
import py_compile
import sys
import typing
from pathlib import Path

root = Path.cwd()
sys.path.insert(0, str(root))

py_files = sorted(
    p for base in ("src", "tests") if (root / base).exists()
    for p in (root / base).rglob("*.py")
)
for path in py_files:
    py_compile.compile(str(path), doraise=True)

checked_hints = 0
for path in py_files:
    rel = path.relative_to(root).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    if not parts:
        continue
    module_name = ".".join(parts)
    module = importlib.import_module(module_name)
    if parts[0] != "src":
        continue
    for obj in list(vars(module).values()):
        if getattr(obj, "__module__", None) != module.__name__:
            continue
        if inspect.isfunction(obj):
            typing.get_type_hints(obj)
            checked_hints += 1
        elif inspect.isclass(obj):
            typing.get_type_hints(obj)
            checked_hints += 1
            for member in obj.__dict__.values():
                fn = getattr(member, "__func__", member)
                if inspect.isfunction(fn):
                    typing.get_type_hints(fn)
                    checked_hints += 1

print(f"Python syntax, imports, and {checked_hints} type hint targets passed.")
""".strip()

BUILD_SCRIPT = """
import py_compile
from pathlib import Path

root = Path.cwd()
build_dir = root / ".agent" / "build"
py_files = sorted(
    p for base in ("src", "tests") if (root / base).exists()
    for p in (root / base).rglob("*.py")
)
for path in py_files:
    rel = path.relative_to(root)
    cfile = build_dir / rel.with_suffix(".pyc")
    cfile.parent.mkdir(parents=True, exist_ok=True)
    py_compile.compile(str(path), cfile=str(cfile), doraise=True)

print(f"Built {len(py_files)} Python files into .agent/build.")
""".strip()


class CommandService:
    """封装受控代码校验命令的执行。"""

    def __init__(self, workspaces: WorkspaceService) -> None:
        self.workspaces = workspaces

    async def run_tests(self, run_id: str) -> CommandResult:
        """在隔离工作区中运行 unittest 测试套件。"""

        workspace = self.workspaces.get_workspace_path(run_id)
        return await self._execute(
            workspace,
            [sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests", "-v"],
            "test",
        )

    async def run_typecheck(self, run_id: str) -> CommandResult:
        """检查工作区 Python 文件语法、模块导入和类型注解有效性。"""

        workspace = self.workspaces.get_workspace_path(run_id)
        return await self._execute(
            workspace,
            [sys.executable, "-B", "-c", TYPECHECK_SCRIPT],
            "typecheck",
        )

    async def run_build(self, run_id: str) -> CommandResult:
        """将工作区源码编译为字节码到 .agent/build 目录。"""

        workspace = self.workspaces.get_workspace_path(run_id)
        return await self._execute(
            workspace,
            [sys.executable, "-B", "-c", BUILD_SCRIPT],
            "build",
        )

    async def run_lint(self, run_id: str) -> CommandResult:
        """检查工作区 Python 文件是否存在行尾空白等格式问题。"""

        started_at = time.perf_counter()
        files = [
            rel_path
            for rel_path in await self.workspaces.list_files(run_id)
            if rel_path.endswith(".py")
        ]
        issues: list[str] = []

        for rel_path in files:
            content = await self.workspaces.read(run_id, rel_path)
            for line_number, line in enumerate(content.splitlines(), start=1):
                if re.search(r"[ \t]+$", line):
                    issues.append(f"{rel_path}:{line_number} 存在行尾空格")

        return {
            "command": "lint",
            "passed": len(issues) == 0,
            "exitCode": 0 if len(issues) == 0 else 1,
            "stdout": f"已检查 {len(files)} 个文件。" if len(issues) == 0 else "",
            "stderr": "\n".join(issues),
            "durationMs": round((time.perf_counter() - started_at) * 1000),
        }

    async def _execute(
        self,
        workspace: Path,
        args: list[str],
        label: str,
    ) -> CommandResult:
        started_at = time.perf_counter()
        env = {
            **os.environ,
            "FORCE_COLOR": "0",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": str(workspace),
        }

        try:
            process = await asyncio.create_subprocess_exec(
                *args,
                cwd=str(workspace),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            try:
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    process.communicate(),
                    timeout=COMMAND_TIMEOUT_SECONDS,
                )
            except TimeoutError:
                process.kill()
                await process.communicate()
                return {
                    "command": label,
                    "passed": False,
                    "exitCode": 1,
                    "stdout": "",
                    "stderr": "命令执行超时。",
                    "durationMs": round((time.perf_counter() - started_at) * 1000),
                }

            exit_code = process.returncode if process.returncode is not None else 1
            stdout = _clip(stdout_bytes.decode("utf-8", errors="replace"))
            stderr = _clip(stderr_bytes.decode("utf-8", errors="replace"))

            return {
                "command": label,
                "passed": exit_code == 0,
                "exitCode": exit_code,
                "stdout": stdout,
                "stderr": stderr if exit_code == 0 else (stderr or "命令执行失败。"),
                "durationMs": round((time.perf_counter() - started_at) * 1000),
            }
        except Exception as error:
            return {
                "command": label,
                "passed": False,
                "exitCode": 1,
                "stdout": "",
                "stderr": _clip(str(error) or "命令执行失败。"),
                "durationMs": round((time.perf_counter() - started_at) * 1000),
            }


def _clip(value: str) -> str:
    if len(value) > MAX_OUTPUT_CHARS:
        return f"{value[:MAX_OUTPUT_CHARS]}\n...输出已截断"
    return value
