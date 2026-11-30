# 软件需求实现与测试修复 Agent（Python 版）

这是第四章的综合实战项目（Python + FastAPI 实现，配套 Vue 3 工作台）。Agent 会把一份小型 Python `task_service` 代码库复制到独立工作区，然后根据自然语言需求读取代码、修改文件、运行测试、更新计划并生成最终报告。

项目提供两种执行方式：

- `AI`：通过 DeepSeek-V4-Flash 动态决定下一步 Action。模型负责需求理解和代码决策，Runtime 负责真正执行工具。
- `Replay`：使用可重复的预设轨迹，不需要 API Key，适合课程演示、测试和排错。

这不是一个可以修改任意仓库的 Cursor 克隆。它只处理三类受控任务，模型不能执行任意 Shell，也不能修改场景白名单以外的文件。

## 启动项目

需要 Python 3.11+、`uv`，以及 Node.js 20.19 或更高版本（用于前端工作台）：

```bash
uv sync
npm install
npm run dev
```

不配置模型密钥时，可以直接使用 Replay 模式。需要体验 AI 模式时，在项目根目录自行创建 `.env`：

```text
DEEPSEEK_API_KEY=你的 DeepSeek API Key
DEEPSEEK_MODEL=deepseek-v4-flash
```

服务端会在启动时读取 `.env`。`DEEPSEEK_MODEL` 没有配置时，默认使用 `deepseek-v4-flash`。

启动以后访问前端工作台：

```text
http://localhost:5178
```

后端 API 地址：

```text
http://localhost:4300/api
```

如果需要构建前端并由 FastAPI 单服务直接托管：

```bash
npm run build
uv run python -m app.main
```

## 三组实验

1. **需求实现（`priority-filter`）**：输入自然语言需求，为 `list_tasks` 增加 `priority` 筛选。Agent 会读取代码、修改三个文件，再运行测试和类型注解检查。
2. **测试修复（`overdue-boundary`）**：修复逾期时间边界。失败测试必须作为证据触发 Replan，任务计划会从 `Plan v1` 更新为 `Plan v2`。
3. **安全重构（`legacy-cleanup`）**：删除废弃文件 `src/legacy/legacy_task_mapper.py`。Agent 先检查引用，Runtime 在删除前暂停，通过 Human-in-the-Loop 获取用户确认。

## 关键目录

```text
app/
├── main.py                              # FastAPI 应用装配、.env 加载与静态资源托管
└── agent/
    ├── agent_types.py                   # Run、Plan、Tool、Trace 与 Scenario 类型定义
    ├── agent_runtime_service.py         # Agent 主循环、预算、终止和审批恢复
    ├── agent_provider_service.py        # AI / Replay Provider 路由
    ├── deepseek_provider_service.py     # DeepSeek 模型调用、有限重试与 JSON 决策解析
    ├── replay_provider_service.py       # 可重复的离线决策轨迹
    ├── agent_context_service.py         # 发送给模型的任务、计划和 Observation
    ├── decision_validator_service.py    # 模型 Action / Replan 的工具、参数和文件边界校验
    ├── scenarios.py                     # 三组任务、计划、白名单与 Replay 轨迹
    ├── tool_registry_service.py         # 受限工具注册与调用
    ├── result_validator_service.py      # Observation 结果校验
    ├── workspace_service.py             # 隔离工作区、文件边界和 Unified Diff
    ├── command_service.py               # unittest、语法与类型注解检查、Lint 和编译检查
    ├── run_store_service.py             # Agent Run 内存索引与 .agent/run.json 持久化
    └── runs_router.py                   # /api REST 接口

fixtures/task_service/                   # 每次 Agent Run 使用的初始 Python 代码库
workspaces/                              # 自动生成的独立运行工作区
web/src/                                 # Agent 工作台前端
tests/                                   # Runtime、Provider 与 FastAPI 接口单元测试
```

模型只会返回结构化决策。Agent 不能执行任意 Shell，也不能读取工作区以外的文件；测试文件不在可写白名单中；删除文件属于高风险工具，必须获得人工批准。

## 验证

```bash
uv run python -B -m compileall -q app tests
uv run python -B -m unittest discover -s tests -v
npm run check
npm run build
```
