"""通关申报领域服务：跨模块业务链路（挂靠→通关）校验。

登记表的航次引用核验与失败回执统一走 ``app.services.registration`` 的
共用办理边界；受理后的补件、撤回和放行申请由 ``app.services.clearance_workflow``
续办，补件始终落在实际受理的申报名下。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.clearance_workflow import workflow
from app.services.registration import boundary


class ClearanceService(BaseModuleService):
    MODULE = "clearance"
    ENTITY = "申报单"
    OPERATION_TERM = "审核申报"
    LIST_FIELDS = ["航次编号", "申报类型", "申报港口", "提交时间", "审批状态", "海关编号", "有效期", "备注说明"]
    REQUIRED_FIELDS = ["航次编号", "申报类型", "申报港口"]
    STATUS_ORDER = ["草稿", "待审核", "审核通过", "已失效"]
    ACTION_RULES = {"审核申报": "审核通过", "退回补充": "草稿", "标记失效": "已失效"}
    NEGATIVE_ACTIONS = []

    def create_entry(
        self,
        values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, list[str]] | tuple[dict[str, Any] | None, str]:
        voyage_ref = str(values.get("航次编号", "") or "")
        expected_receipt_no = str(
            values.get("航次登记回执号") or values.get("登记回执号") or ""
        ).strip()

        outcome = boundary.register(
            module=self.MODULE,
            entity=self.ENTITY,
            values=values,
            required_fields=self.REQUIRED_FIELDS,
            checks=[
                lambda: boundary.voyage_reference(
                    voyage_ref, expected_receipt_no=expected_receipt_no),
            ],
            persist=lambda: super(ClearanceService, self).create_entry(values)[0],
            failure_prefix="申报登记失败：",
            success_message=f"{self.ENTITY}已登记",
            request_id=str(
                values.get("request_id") or values.get("办理请求号") or ""
            ).strip(),
            build_attribution=_clearance_attribution,
            on_persisted=_record_consumption,
        )

        if outcome.ok:
            return outcome.entry, []
        if outcome.missing:
            return None, outcome.missing
        return None, outcome.message

    # ---------------------------------------------------------------- 补件
    def submit_supplement(
        self, entry_id: int, values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        with workflow.lock:
            entry = self.get_entry(entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            return workflow.submit_supplement(entry, values)

    def review_supplement(
        self, entry_id: int, supplement_id: int,
    ) -> tuple[dict[str, Any] | None, str]:
        return workflow.review_supplement(entry_id, supplement_id)

    def deliver_review(
        self, entry_id: int, supplement_id: int,
    ) -> tuple[dict[str, Any] | None, str]:
        return workflow.deliver_review(entry_id, supplement_id)

    def withdraw_supplement(
        self, entry_id: int, supplement_id: int, reason: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        return workflow.withdraw_supplement(entry_id, supplement_id, reason)

    def workflow_view(self, entry_id: int) -> dict[str, Any] | None:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None
        return workflow.workflow(entry)


def _clearance_attribution(
    entry: dict[str, Any],
    receipt,
) -> dict[str, Any]:
    """把申报实际采用的航次、其登记回执和归属快照固化在申报名下。"""
    voyage_id = str(entry.get("航次编号", ""))
    voyage_receipt = boundary.receipt_for("voyage", int(voyage_id)) if voyage_id.isdigit() else None
    voyage_attribution = boundary.voyage_attribution(voyage_id)
    return {
        "航次编号": voyage_id,
        "航次登记回执号": voyage_receipt.no if voyage_receipt else "",
        "航次归属": dict(voyage_attribution) if voyage_attribution else {},
        "申报登记回执号": receipt.no,
    }


def _record_consumption(
    entry: dict[str, Any], receipt, checks,
) -> None:
    if checks:
        check = checks[0]
        attribution = dict(check.details)
    else:
        attribution = {}
    if "航次登记回执号" not in attribution:
        attribution["航次登记回执号"] = attribution.get("登记回执号", "")
    attribution.update({
        "申报登记回执号": receipt.no,
        "航次编号": str(entry.get("航次编号", "")),
        "申报港口": str(entry.get("申报港口", "")),
    })
    boundary.record_consumption("clearance", int(entry["id"]), attribution)
