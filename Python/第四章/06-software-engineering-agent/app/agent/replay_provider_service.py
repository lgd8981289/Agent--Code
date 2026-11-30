"""离线可重复决策轨迹 Provider：不依赖外部模型 API。"""

from __future__ import annotations

import copy
from uuid import uuid4

from app.agent.agent_types import AgentRun, ProviderResult, ToolAction
from app.agent.scenarios import get_scenario


class ReplayProviderService:
    """使用固定决策轨迹复现实验，不依赖模型 API。"""

    async def next(self, run: AgentRun) -> ProviderResult:
        scenario = get_scenario(run["scenarioId"])
        playbook = scenario["playbook"]
        cursor = run["playbookCursor"]

        if cursor >= len(playbook):
            return {
                "decision": {"type": "final", "summary": "场景决策已经执行完毕。"},
                "source": "replay",
                "model": None,
            }

        template = playbook[cursor]

        if template["type"] == "action":
            action: ToolAction = {
                "id": str(uuid4()),
                "toolName": template["toolName"],
                "arguments": copy.deepcopy(template["arguments"]),
                "reasoning": template["reasoning"],
            }
            if "stepId" in template:
                action["stepId"] = template["stepId"]
            if "completesStepIds" in template:
                action["completesStepIds"] = copy.deepcopy(template["completesStepIds"])
            if "recovery" in template:
                action["recovery"] = copy.deepcopy(template["recovery"])

            return {
                "decision": {"type": "action", "action": action},
                "source": "replay",
                "model": None,
            }

        if template["type"] == "replan":
            latest_failure = next(
                (
                    item
                    for item in reversed(run["observations"])
                    if item["data"].get("passed") is False
                ),
                None,
            )
            replan_decision = copy.deepcopy(template)
            if "evidenceIds" not in replan_decision or replan_decision["evidenceIds"] is None:
                replan_decision["evidenceIds"] = [latest_failure["id"]] if latest_failure else []

            return {
                "decision": replan_decision,
                "source": "replay",
                "model": None,
            }

        return {
            "decision": copy.deepcopy(template),
            "source": "replay",
            "model": None,
        }
