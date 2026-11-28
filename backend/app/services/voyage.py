"""航次编排领域服务：跨模块业务链路（船舶+航线→航次、租船合约→航次）校验。

登记表的航次引用核验、失败回执和受理回执统一交给
``app.services.registration`` 的共用办理边界，本模块只声明引用探针和落库动作。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.cross_module import charter_active_for_vessel
from app.services.registration import (
    ReferenceCheck,
    boundary,
    build_voyage_attribution,
)


class VoyageService(BaseModuleService):
    MODULE = "voyage"
    ENTITY = "航次"
    OPERATION_TERM = "签认航次"
    LIST_FIELDS = ["船舶编号", "航线编号", "计划离港", "计划到港", "实际离港", "实际到港", "航次状态", "备注说明"]
    REQUIRED_FIELDS = ["船舶编号", "航线编号", "计划离港"]
    STATUS_ORDER = ["草稿", "待签认", "已签认", "已完成"]
    ACTION_RULES = {"签认航次": "已签认", "推迟离港": "待签认", "标记完成": "已完成"}
    NEGATIVE_ACTIONS = []

    def _charter_check(self, vessel_id: str) -> ReferenceCheck:
        ok, message = charter_active_for_vessel(vessel_id)
        return ReferenceCheck(
            label="租船合约",
            module="charter",
            reference=str(vessel_id or ""),
            ok=ok,
            message=message,
        )

    def create_entry(
        self,
        values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, list[str]] | tuple[dict[str, Any] | None, str]:
        vessel_id = str(values.get("船舶编号", "") or "")
        route_id = str(values.get("航线编号", "") or "")

        # 引用核验顺序与原逻辑一致：船舶→航线→租船合约。
        # 说明只对应本次实际检查到的引用，未轮到检查的引用不会出现在回执里。
        checks = [
            lambda: boundary.status_reference(
                "vessel", vessel_id, ["已确认"], "船舶"),
            lambda: boundary.status_reference(
                "route", route_id, ["已确认"], "航线"),
            lambda: self._charter_check(vessel_id),
        ]

        outcome = boundary.register(
            module=self.MODULE,
            entity=self.ENTITY,
            values=values,
            required_fields=self.REQUIRED_FIELDS,
            checks=checks,
            persist=lambda: super(VoyageService, self).create_entry(values)[0],
            failure_prefix="创建航次失败：",
            success_message=f"{self.ENTITY}已登记",
            request_id=_request_id(values),
            build_attribution=build_voyage_attribution,
        )

        if outcome.ok:
            return outcome.entry, []
        if outcome.missing:
            return None, outcome.missing
        return None, outcome.message

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        # 标记完成时触发舱单待签发
        result, msg = super().run_action(entry_id, action)
        if result is not None and action == "标记完成":
            from app.services.cross_module import voyage_complete_triggers_manifest
            from app.store import store
            voyage = store.find("voyage", entry_id)
            if voyage and voyage_complete_triggers_manifest(entry_id):
                msg = "航次已完成，请关注舱单编制"
        return result, msg


def _request_id(values: dict[str, Any]) -> str:
    return str(
        values.get("request_id")
        or values.get("办理请求号")
        or ""
    ).strip()
