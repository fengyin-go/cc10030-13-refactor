"""港口挂靠领域服务：跨模块业务链路（航次→挂靠、挂靠→通关）校验。

申报离港不只改挂靠状态：先由通关申报的补件/撤回办理结果判定能否正式放行，
错件撤回后港口挂靠不能凭它离港，只能留下一张“此前是否已受理”的待执行申请。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.clearance_workflow import workflow
from app.services.cross_module import port_call_in_sequence, voyage_exists


class PortCallService(BaseModuleService):
    MODULE = "port_call"
    ENTITY = "挂靠记录"
    OPERATION_TERM = "确认挂靠"
    LIST_FIELDS = ["航次编号", "挂靠港口", "预计到港", "实际到港", "离港时间", "停留原因", "代理人员", "备注说明"]
    REQUIRED_FIELDS = ["航次编号", "挂靠港口", "预计到港"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已离港"]
    ACTION_RULES = {"确认挂靠": "已确认", "延长停留": "待确认", "申报离港": "已离港"}
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]] | tuple[dict[str, Any] | None, str]:
        # 跨模块校验必须在创建条目之前执行，避免自身条目影响顺序判断

        # 跨模块校验：航次必须存在
        voyage_id = values.get("航次编号", "")
        if voyage_id:
            ok, msg = voyage_exists(voyage_id)
            if not ok:
                return None, f"挂靠登记失败：{msg}"

        # 跨模块校验：前一个挂靠必须已离港
        if voyage_id:
            ok, msg = port_call_in_sequence(voyage_id)
            if not ok:
                return None, f"挂靠登记失败：{msg}"

        # 基础必填校验和创建
        entry, missing = super().create_entry(values)
        if entry is None:
            return None, missing
        return entry, []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action == "申报离港":
            entry = self.get_entry(entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            with workflow.lock:
                allowed, message = workflow.declare_departure(entry)
                if not allowed:
                    # 放行申请留在待执行，挂靠状态不前进，原出口保留说明。
                    return None, message
                result, base_message = super().run_action(entry_id, action)
                return result, f"{base_message}；{message}"
        return super().run_action(entry_id, action)
