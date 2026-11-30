"""Software Engineering Agent 的核心类型定义。"""

from __future__ import annotations

from typing import Any, Literal, NotRequired, TypedDict

RunStatus = Literal[
    "created",
    "planning",
    "running",
    "waiting_approval",
    "completed",
    "completed_with_warnings",
    "stopped",
    "failed",
    "cancelled",
    "human_handoff",
]

RunMode = Literal["ai", "replay"]

PlanStepStatus = Literal["pending", "running", "completed", "cancelled"]

TraceEventType = Literal[
    "run",
    "plan",
    "decision",
    "action",
    "observation",
    "validation",
    "recovery",
    "approval",
    "report",
]

ToolName = Literal[
    "list_files",
    "search_code",
    "read_file",
    "apply_patch",
    "delete_file",
    "install_dependency",
    "run_tests",
    "run_typecheck",
    "run_lint",
    "run_build",
    "get_git_diff",
]


class PlanStepInput(TypedDict):
    id: str
    title: str
    description: str
    dependsOn: list[str]


class PlanStep(TypedDict):
    id: str
    title: str
    description: str
    status: PlanStepStatus
    dependsOn: list[str]
    createdInVersion: int
    completedAt: NotRequired[str]


class PlanState(TypedDict):
    version: int
    goal: str
    status: Literal["active", "completed", "stopped"]
    steps: list[PlanStep]


class RunLimits(TypedDict):
    maxIterations: int
    maxToolCalls: int
    maxFilesChanged: int
    maxDurationMs: int
    maxSameAction: int


class RunUsage(TypedDict):
    iterations: int
    toolCalls: int
    commandRuns: int
    filesRead: int
    filesChanged: int
    approvalWaitMs: int
    recoveryCount: int
    modelCalls: int
    promptTokens: int
    completionTokens: int
    modelLatencyMs: int


class ActionRecovery(TypedDict, total=False):
    maxRetries: NotRequired[int]
    retryDelayMs: NotRequired[int]
    fallbackTool: NotRequired[ToolName]


class ToolAction(TypedDict):
    id: str
    toolName: ToolName
    arguments: dict[str, Any]
    stepId: NotRequired[str]
    reasoning: str
    completesStepIds: NotRequired[list[str]]
    recovery: NotRequired[ActionRecovery]


class ToolObservation(TypedDict):
    id: str
    actionId: str
    toolName: ToolName
    ok: bool
    summary: str
    data: dict[str, Any]
    evidenceKey: str
    createdAt: str


class TraceEvent(TypedDict):
    id: str
    type: TraceEventType
    title: str
    summary: str
    status: Literal["info", "success", "warning", "error"]
    createdAt: str
    stepId: NotRequired[str]
    toolName: NotRequired[ToolName]
    data: NotRequired[dict[str, Any]]


class PendingApproval(TypedDict):
    action: ToolAction
    risk: Literal["high"]
    title: str
    description: str
    requestedAt: str


class VerificationState(TypedDict):
    testsPassed: bool | None
    typecheckPassed: bool | None
    lintPassed: bool | None
    buildPassed: bool | None
    lastCommand: NotRequired[str]
    changedPaths: list[str]
    deletedPaths: list[str]


class FinalReport(TypedDict):
    status: RunStatus
    summary: str
    completedCriteria: list[str]
    remainingIssues: list[str]
    changedPaths: list[str]
    deletedPaths: list[str]
    verification: VerificationState
    stopReason: str


class ExecutionFailure(TypedDict):
    id: str
    actionId: NotRequired[str]
    toolName: NotRequired[ToolName]
    stepId: NotRequired[str]
    message: str
    createdAt: str


class AgentRun(TypedDict):
    id: str
    scenarioId: str
    title: str
    requirement: str
    mode: RunMode
    model: str | None
    status: RunStatus
    createdAt: str
    updatedAt: str
    startedAt: NotRequired[str]
    completedAt: NotRequired[str]
    completionCriteria: list[str]
    plan: PlanState
    limits: RunLimits
    usage: RunUsage
    trace: list[TraceEvent]
    observations: list[ToolObservation]
    failures: list[ExecutionFailure]
    pendingApproval: PendingApproval | None
    approvedActionIds: list[str]
    rejectedActionIds: list[str]
    actionFingerprints: dict[str, int]
    playbookCursor: int
    verification: VerificationState
    report: FinalReport | None
    stopReason: str | None


class ActionTemplate(TypedDict):
    type: Literal["action"]
    toolName: ToolName
    arguments: dict[str, Any]
    stepId: NotRequired[str]
    reasoning: str
    completesStepIds: NotRequired[list[str]]
    recovery: NotRequired[ActionRecovery]


class ReplanTemplate(TypedDict):
    type: Literal["replan"]
    reason: str
    evidenceIds: NotRequired[list[str]]
    cancelStepIds: NotRequired[list[str]]
    newSteps: list[PlanStepInput]


class FinalTemplate(TypedDict):
    type: Literal["final"]
    summary: str


DecisionTemplate = ActionTemplate | ReplanTemplate | FinalTemplate


class ActionDecision(TypedDict):
    type: Literal["action"]
    action: ToolAction


AgentDecision = ActionDecision | ReplanTemplate | FinalTemplate


class ProviderUsage(TypedDict):
    promptTokens: int
    completionTokens: int
    totalTokens: int


class ProviderResult(TypedDict):
    decision: AgentDecision
    source: RunMode
    model: str | None
    latencyMs: NotRequired[int]
    usage: NotRequired[ProviderUsage]


class WorkspacePolicy(TypedDict):
    writablePaths: list[str]
    deletablePaths: list[str]
    instructions: list[str]


class ScenarioExpected(TypedDict, total=False):
    changedPaths: NotRequired[list[str]]
    deletedPaths: NotRequired[list[str]]
    requireTests: NotRequired[bool]
    requireTypecheck: NotRequired[bool]
    requirePlanVersion: NotRequired[int]


class ScenarioDefinition(TypedDict):
    id: str
    title: str
    shortDescription: str
    requirement: str
    category: Literal["feature", "bugfix", "refactor"]
    overlay: NotRequired[str]
    completionCriteria: list[str]
    initialSteps: list[PlanStepInput]
    playbook: list[DecisionTemplate]
    workspacePolicy: WorkspacePolicy
    expected: ScenarioExpected


class CommandResult(TypedDict):
    command: str
    passed: bool
    exitCode: int
    stdout: str
    stderr: str
    durationMs: int


class ToolDescriptor(TypedDict):
    name: ToolName
    description: str
    risk: Literal["low", "high"]


class ValidationResult(TypedDict):
    valid: bool
    code: str
    summary: str
