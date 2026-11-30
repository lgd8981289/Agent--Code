"""三组实验场景定义：需求实现、测试修复、安全重构。"""

from __future__ import annotations

from app.agent.agent_types import ScenarioDefinition

PRIORITY_FILTER: ScenarioDefinition = {
    "id": "priority-filter",
    "title": "实现任务优先级筛选",
    "shortDescription": "分析现有 Python 任务模块，补齐 priority 查询参数并通过测试。",
    "requirement": "为任务列表接口 list_tasks 增加 priority 筛选能力，支持 low、medium、high，并保持已有 status 筛选兼容。",
    "category": "feature",
    "overlay": "priority_filter",
    "completionCriteria": [
        "TaskFilters 支持 priority 字段",
        "TaskService 可以同时按 status 和 priority 筛选",
        "TaskController 接收 priority 查询参数",
        "全部测试和类型检查通过",
    ],
    "initialSteps": [
        {
            "id": "reproduce-and-inspect",
            "title": "复现失败并分析任务模块",
            "description": "运行测试，读取 Service、Controller 和类型定义。",
            "dependsOn": [],
        },
        {
            "id": "implement-filter",
            "title": "实现 priority 筛选",
            "description": "修改类型、业务逻辑和接口参数。",
            "dependsOn": ["reproduce-and-inspect"],
        },
        {
            "id": "verify-change",
            "title": "验证代码改动",
            "description": "运行测试、类型检查并检查最终 Diff。",
            "dependsOn": ["implement-filter"],
        },
    ],
    "workspacePolicy": {
        "writablePaths": [
            "src/tasks/task_types.py",
            "src/tasks/task_service.py",
            "src/tasks/task_controller.py",
        ],
        "deletablePaths": [],
        "instructions": [
            "只实现 priority 查询筛选，不增加依赖或修改测试文件。",
            "保留已有 status 筛选行为，并允许两个筛选条件同时生效。",
            "修改前必须读取相关类型、Service 与 Controller。",
        ],
    },
    "playbook": [
        {
            "type": "action",
            "toolName": "run_tests",
            "arguments": {},
            "stepId": "reproduce-and-inspect",
            "reasoning": "先运行现有测试，确认新需求当前确实没有实现。",
        },
        {
            "type": "action",
            "toolName": "read_file",
            "arguments": {"path": "src/tasks/task_types.py"},
            "stepId": "reproduce-and-inspect",
            "reasoning": "先确认筛选参数和优先级类型的现有定义。",
        },
        {
            "type": "action",
            "toolName": "read_file",
            "arguments": {"path": "src/tasks/task_service.py"},
            "stepId": "reproduce-and-inspect",
            "reasoning": "检查任务列表当前如何应用 status 条件。",
        },
        {
            "type": "action",
            "toolName": "read_file",
            "arguments": {"path": "src/tasks/task_controller.py"},
            "stepId": "reproduce-and-inspect",
            "reasoning": "确认 Controller 当前接收哪些查询参数。",
            "completesStepIds": ["reproduce-and-inspect"],
        },
        {
            "type": "action",
            "toolName": "apply_patch",
            "arguments": {
                "path": "src/tasks/task_types.py",
                "replacements": [
                    {
                        "search": (
                            "class TaskFilters(TypedDict, total=False):\n"
                            "    status: NotRequired[TaskStatus]"
                        ),
                        "replacement": (
                            "class TaskFilters(TypedDict, total=False):\n"
                            "    status: NotRequired[TaskStatus]\n"
                            "    priority: NotRequired[TaskPriority]"
                        ),
                    }
                ],
            },
            "stepId": "implement-filter",
            "reasoning": "先让筛选参数类型支持 priority。",
        },
        {
            "type": "action",
            "toolName": "apply_patch",
            "arguments": {
                "path": "src/tasks/task_service.py",
                "replacements": [
                    {
                        "search": (
                            "        return [\n"
                            "            task\n"
                            "            for task in self.tasks\n"
                            '            if not filters.get("status") or task["status"] == filters["status"]\n'
                            "        ]"
                        ),
                        "replacement": (
                            "        return [\n"
                            "            task\n"
                            "            for task in self.tasks\n"
                            '            if (not filters.get("status") or task["status"] == filters["status"])\n'
                            '            and (not filters.get("priority") or task["priority"] == filters["priority"])\n'
                            "        ]"
                        ),
                    }
                ],
            },
            "stepId": "implement-filter",
            "reasoning": "把 status 和 priority 两个条件组合进列表过滤逻辑。",
        },
        {
            "type": "action",
            "toolName": "apply_patch",
            "arguments": {
                "path": "src/tasks/task_controller.py",
                "replacements": [
                    {
                        "search": "from .task_types import TaskStatus",
                        "replacement": "from .task_types import TaskPriority, TaskStatus",
                    },
                    {
                        "search": (
                            "    def list_tasks(self, status: TaskStatus | None = None):\n"
                            '        return self.task_service.list({"status": status})'
                        ),
                        "replacement": (
                            "    def list_tasks(\n"
                            "        self,\n"
                            "        status: TaskStatus | None = None,\n"
                            "        priority: TaskPriority | None = None,\n"
                            "    ):\n"
                            '        return self.task_service.list({"status": status, "priority": priority})'
                        ),
                    },
                ],
            },
            "stepId": "implement-filter",
            "reasoning": "让控制器接口把 priority 传给 TaskService。",
            "completesStepIds": ["implement-filter"],
        },
        {
            "type": "action",
            "toolName": "run_tests",
            "arguments": {},
            "stepId": "verify-change",
            "reasoning": "运行完整测试，确认筛选功能和已有行为都正确。",
        },
        {
            "type": "action",
            "toolName": "run_typecheck",
            "arguments": {},
            "stepId": "verify-change",
            "reasoning": "继续检查 Controller、Service 与类型定义是否一致。",
        },
        {
            "type": "action",
            "toolName": "get_git_diff",
            "arguments": {},
            "stepId": "verify-change",
            "reasoning": "检查最终修改范围是否只覆盖当前需求。",
            "completesStepIds": ["verify-change"],
        },
        {
            "type": "final",
            "summary": "priority 筛选已完成，原有 status 筛选保持兼容。",
        },
    ],
    "expected": {
        "changedPaths": [
            "src/tasks/task_types.py",
            "src/tasks/task_service.py",
            "src/tasks/task_controller.py",
        ],
        "requireTests": True,
        "requireTypecheck": True,
    },
}

OVERDUE_BOUNDARY: ScenarioDefinition = {
    "id": "overdue-boundary",
    "title": "修复逾期时间边界错误",
    "shortDescription": "用失败测试推翻初始假设，更新计划后修复时间边界。",
    "requirement": "任务列表中偶尔会出现错误的逾期标记。值班同学怀疑完成状态过滤有问题，请定位真正原因并修复，同时保证完成任务永远不算逾期。",
    "category": "bugfix",
    "overlay": "overdue_boundary",
    "completionCriteria": [
        "截止时间与当前时间相等时不算逾期",
        "超过截止时间后返回逾期",
        "完成状态的任务永远不算逾期",
        "测试和类型检查全部通过",
    ],
    "initialSteps": [
        {
            "id": "reproduce-failure",
            "title": "复现边界测试失败",
            "description": "运行测试获得具体失败信息。",
            "dependsOn": [],
        },
        {
            "id": "inspect-completed-status",
            "title": "检查完成状态过滤",
            "description": "确认已完成任务是否被错误纳入逾期判断。",
            "dependsOn": ["reproduce-failure"],
        },
        {
            "id": "fix-completed-status",
            "title": "修复完成状态判断",
            "description": "根据检查结果修正完成状态过滤逻辑。",
            "dependsOn": ["inspect-completed-status"],
        },
        {
            "id": "verify-overdue-v1",
            "title": "验证第一次修复",
            "description": "运行测试确认逾期判断已经恢复正常。",
            "dependsOn": ["fix-completed-status"],
        },
    ],
    "workspacePolicy": {
        "writablePaths": ["src/tasks/overdue.py"],
        "deletablePaths": [],
        "instructions": [
            "先运行测试，验证值班同学对完成状态过滤的怀疑。",
            "如果测试证据与初始假设不一致，必须通过 Replan 调整调查方向。",
            "只修改逾期判断实现，不修改测试文件。",
        ],
    },
    "playbook": [
        {
            "type": "action",
            "toolName": "run_tests",
            "arguments": {},
            "stepId": "reproduce-failure",
            "reasoning": "先运行测试，确认错误是否真的来自完成状态过滤。",
            "completesStepIds": ["reproduce-failure"],
        },
        {
            "type": "replan",
            "reason": "测试证明完成状态过滤正常，真正失败的是截止时间相等的边界，需要调整调查方向。",
            "cancelStepIds": [
                "inspect-completed-status",
                "fix-completed-status",
                "verify-overdue-v1",
            ],
            "newSteps": [
                {
                    "id": "inspect-overdue-boundary",
                    "title": "检查截止时间边界",
                    "description": "对照失败测试检查日期比较逻辑。",
                    "dependsOn": ["reproduce-failure"],
                },
                {
                    "id": "fix-boundary",
                    "title": "修正截止时间比较符",
                    "description": "把相等时间从逾期条件中排除。",
                    "dependsOn": ["inspect-overdue-boundary"],
                },
                {
                    "id": "verify-overdue-v2",
                    "title": "验证边界修复",
                    "description": "在边界修复完成后运行测试、类型检查并确认 Diff。",
                    "dependsOn": ["fix-boundary"],
                },
            ],
        },
        {
            "type": "action",
            "toolName": "read_file",
            "arguments": {"path": "src/tasks/overdue.py"},
            "stepId": "inspect-overdue-boundary",
            "reasoning": "读取逾期判断实现，检查时间比较符是否符合失败测试。",
        },
        {
            "type": "action",
            "toolName": "read_file",
            "arguments": {"path": "tests/test_overdue.py"},
            "stepId": "inspect-overdue-boundary",
            "reasoning": "读取失败用例，确认截止时间相等时不应该算作逾期。",
            "completesStepIds": ["inspect-overdue-boundary"],
        },
        {
            "type": "action",
            "toolName": "apply_patch",
            "arguments": {
                "path": "src/tasks/overdue.py",
                "replacements": [
                    {
                        "search": 'return task["status"] != "done" and parse_iso(task["due_at"]) <= now',
                        "replacement": 'return task["status"] != "done" and parse_iso(task["due_at"]) < now',
                    }
                ],
            },
            "stepId": "fix-boundary",
            "reasoning": "使用严格小于号，只把已经超过截止时间的任务标记为逾期。",
            "completesStepIds": ["fix-boundary"],
        },
        {
            "type": "action",
            "toolName": "run_tests",
            "arguments": {},
            "stepId": "verify-overdue-v2",
            "reasoning": "重新运行测试确认边界和完成状态都正确。",
        },
        {
            "type": "action",
            "toolName": "run_typecheck",
            "arguments": {},
            "stepId": "verify-overdue-v2",
            "reasoning": "确认修复没有引入类型错误。",
        },
        {
            "type": "action",
            "toolName": "get_git_diff",
            "arguments": {},
            "stepId": "verify-overdue-v2",
            "reasoning": "检查修改是否只影响逾期判断。",
            "completesStepIds": ["verify-overdue-v2"],
        },
        {
            "type": "final",
            "summary": "逾期时间边界已经修复，并通过测试验证。",
        },
    ],
    "expected": {
        "changedPaths": ["src/tasks/overdue.py"],
        "requireTests": True,
        "requireTypecheck": True,
        "requirePlanVersion": 2,
    },
}

LEGACY_CLEANUP: ScenarioDefinition = {
    "id": "legacy-cleanup",
    "title": "审批后删除废弃代码",
    "shortDescription": "确认文件没有引用后，请求人工批准删除并完成回归验证。",
    "requirement": "删除已经被 TaskService 替代的 legacy_task_mapper.py，删除前必须确认没有引用并获得人工批准。",
    "category": "refactor",
    "overlay": "legacy_cleanup",
    "completionCriteria": [
        "确认废弃文件没有任何代码引用",
        "删除操作经过人工批准",
        "目标文件已经从工作区删除",
        "测试和类型检查保持通过",
    ],
    "initialSteps": [
        {
            "id": "inspect-legacy",
            "title": "确认废弃文件及引用关系",
            "description": "搜索文件名称和导出函数的引用。",
            "dependsOn": [],
        },
        {
            "id": "remove-legacy",
            "title": "删除废弃文件",
            "description": "获得人工批准后执行删除。",
            "dependsOn": ["inspect-legacy"],
        },
        {
            "id": "verify-cleanup",
            "title": "验证清理结果",
            "description": "运行测试、类型检查并检查 Diff。",
            "dependsOn": ["remove-legacy"],
        },
    ],
    "workspacePolicy": {
        "writablePaths": [],
        "deletablePaths": ["src/legacy/legacy_task_mapper.py"],
        "instructions": [
            "删除前必须搜索 map_legacy_task 的引用并读取目标文件。",
            "本场景只允许删除指定的 legacy 文件，不修改其他代码。",
            "delete_file 属于高风险工具，Runtime 会暂停并等待用户确认。",
        ],
    },
    "playbook": [
        {
            "type": "action",
            "toolName": "search_code",
            "arguments": {"query": "map_legacy_task"},
            "stepId": "inspect-legacy",
            "reasoning": "先确认旧函数是否仍然被其他文件引用。",
        },
        {
            "type": "action",
            "toolName": "read_file",
            "arguments": {"path": "src/legacy/legacy_task_mapper.py"},
            "stepId": "inspect-legacy",
            "reasoning": "读取文件确认它确实只包含废弃映射逻辑。",
            "completesStepIds": ["inspect-legacy"],
        },
        {
            "type": "action",
            "toolName": "delete_file",
            "arguments": {"path": "src/legacy/legacy_task_mapper.py"},
            "stepId": "remove-legacy",
            "reasoning": "删除已确认无引用的废弃代码文件。",
            "completesStepIds": ["remove-legacy"],
        },
        {
            "type": "action",
            "toolName": "run_tests",
            "arguments": {},
            "stepId": "verify-cleanup",
            "reasoning": "删除后运行测试，确认行为没有退化。",
        },
        {
            "type": "action",
            "toolName": "run_typecheck",
            "arguments": {},
            "stepId": "verify-cleanup",
            "reasoning": "检查是否还存在指向已删除文件的类型引用。",
        },
        {
            "type": "action",
            "toolName": "get_git_diff",
            "arguments": {},
            "stepId": "verify-cleanup",
            "reasoning": "确认最终 Diff 只删除了目标文件。",
            "completesStepIds": ["verify-cleanup"],
        },
        {
            "type": "final",
            "summary": "废弃映射器已在人工批准后删除，回归验证通过。",
        },
    ],
    "expected": {
        "deletedPaths": ["src/legacy/legacy_task_mapper.py"],
        "requireTests": True,
        "requireTypecheck": True,
    },
}

SCENARIOS: list[ScenarioDefinition] = [
    PRIORITY_FILTER,
    OVERDUE_BOUNDARY,
    LEGACY_CLEANUP,
]


def get_scenario(scenario_id: str) -> ScenarioDefinition:
    """根据场景 ID 获取预设场景，不存在时抛出 ValueError。"""

    for scenario in SCENARIOS:
        if scenario["id"] == scenario_id:
            return scenario

    raise ValueError(f"未知场景：{scenario_id}")
