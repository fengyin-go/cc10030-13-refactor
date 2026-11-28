"""通关申报办理流程：补件审核、错件撤回与港口挂靠放行申请。

本流程与登记受理共用同一把办理锁：登记回执、补件和放行申请按顺序结算，
因此“审核结果”和“撤回”落在同一时间窗口时不会互相覆盖，办理页可以说明
错件到底是随首轮审理生效后被撤回，还是在审核生效前已经撤下。

关键约束：
* 补件始终挂在通关申报原来的受理号下，新件不会另开受理号；
* 审核提交先受理、审核结果可以暂留（送达前不生效）；
* 错件发起撤回后，港口挂靠不能用它完成正式放行，只能进入待执行；
* 每次放行申请都留下“此前是否已受理”的回执，后续申请不会覆盖原申请。
"""
from __future__ import annotations

from typing import Any

from app.services.registration import boundary
from app.store import store

SUPPLEMENT_PENDING = "待审核"
SUPPLEMENT_REVIEW_ACCEPTED = "审核已受理"
SUPPLEMENT_APPROVED = "审核通过"
SUPPLEMENT_WITHDRAWN = "已撤回"

RELEASE_PENDING = "待执行"
RELEASE_GRANTED = "已放行"
RELEASE_REVOKED = "已撤销"

CONCLUSION_EFFECTIVE_THEN_WITHDRAWN = "错件曾随首轮审理生效后被撤回"
CONCLUSION_WITHDRAWN_BEFORE_EFFECTIVE = "错件在审核生效前已经撤下"


class ClearanceWorkflow:
    """通关申报的补件与放行办理记录（内存实现，和示例数据一起复位）。"""

    def __init__(self) -> None:
        self._seq = 0
        self._supplements: dict[int, list[dict[str, Any]]] = {}
        self._releases: dict[int, list[dict[str, Any]]] = {}
        self._supplement_requests: dict[tuple[int, str], dict[str, Any]] = {}
        self._notes: dict[int, list[str]] = {}

    @property
    def lock(self):
        return boundary.lock

    def _next(self, prefix: str) -> tuple[int, str]:
        self._seq += 1
        return self._seq, f"{prefix}-{self._seq:06d}"

    # ---------------------------------------------------------------- 查询
    def supplements(self, clearance_id: int) -> list[dict[str, Any]]:
        return self._supplements.setdefault(int(clearance_id), [])

    def releases(self, clearance_id: int) -> list[dict[str, Any]]:
        return self._releases.setdefault(int(clearance_id), [])

    def notes(self, clearance_id: int) -> list[str]:
        return self._notes.setdefault(int(clearance_id), [])

    def _supplement(self, clearance_id: int, supplement_id: int) -> dict[str, Any] | None:
        for row in self.supplements(clearance_id):
            if int(row["id"]) == int(supplement_id):
                return row
        return None

    def releases_for_port_call(self, port_call_id: int) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for clearance_id, rows in self._releases.items():
            for row in rows:
                if int(row.get("挂靠记录编号", 0)) == int(port_call_id):
                    found.append(row)
        return found

    # ------------------------------------------------------------ 补件登记
    def submit_supplement(
        self,
        clearance: dict[str, Any],
        values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        clearance_id = int(clearance["id"])
        material = str(values.get("证明材料") or values.get("补件材料") or "").strip()
        if not material:
            return None, "补件登记失败：缺少必填字段：证明材料"
        request_id = str(
            values.get("request_id") or values.get("办理请求号") or ""
        ).strip()
        with self.lock:
            if request_id:
                cached = self._supplement_requests.get((clearance_id, request_id))
                if cached is not None:
                    return cached, f"补件已受理（原受理号 {cached.get('原受理号', '')}）"

            receipt = boundary.receipt_for("clearance", clearance_id)
            seq, no = self._next("BJ")
            row = {
                "id": seq,
                "受理号": no,
                "原受理号": receipt.no if receipt else "",
                "申报单编号": clearance_id,
                "证明材料": material,
                "适用港口": str(
                    values.get("适用港口") or clearance.get("申报港口", "")
                ).strip(),
                "材料来源": str(values.get("材料来源", "")).strip(),
                "状态": SUPPLEMENT_PENDING,
                "审核结果": "",
                "审核是否送达": False,
                "审核是否生效": False,
                "错件": False,
                "撤回结论": "",
                "办理说明": "补件已登记，等待按原受理号审核",
                "办理序号": seq,
            }
            self.supplements(clearance_id).append(row)
            self.notes(clearance_id).append(
                f"补件 {no} 已登记在原受理号 {row['原受理号'] or '（无回执）'} 下"
            )
            if request_id:
                self._supplement_requests[(clearance_id, request_id)] = row
            return row, f"补件已受理：{no}"

    # ------------------------------------------------------------ 补件审核
    def review_supplement(
        self,
        clearance_id: int,
        supplement_id: int,
    ) -> tuple[dict[str, Any] | None, str]:
        with self.lock:
            row = self._supplement(clearance_id, supplement_id)
            if row is None:
                return None, f"补件 {supplement_id} 不存在"
            if row["状态"] == SUPPLEMENT_WITHDRAWN:
                return None, "补件已撤回，不能再审核"
            if row["状态"] == SUPPLEMENT_APPROVED:
                return None, "补件审核已生效，无需重复审核"
            if row["状态"] == SUPPLEMENT_REVIEW_ACCEPTED:
                return None, "补件审核已受理，审核结果暂留未送达"
            row["状态"] = SUPPLEMENT_REVIEW_ACCEPTED
            row["审核结果"] = "审核通过（暂留）"
            row["审核是否送达"] = False
            row["审核是否生效"] = False
            row["办理说明"] = "审核提交已受理，审核结果暂留，回执尚未发出"
            self.notes(clearance_id).append(
                f"补件 {row['受理号']} 审核提交已受理，审核结果暂留"
            )
            return row, f"补件审核已受理：{row['受理号']}（审核结果暂留）"

    def deliver_review(
        self,
        clearance_id: int,
        supplement_id: int,
    ) -> tuple[dict[str, Any] | None, str]:
        with self.lock:
            row = self._supplement(clearance_id, supplement_id)
            if row is None:
                return None, f"补件 {supplement_id} 不存在"
            if row["状态"] == SUPPLEMENT_WITHDRAWN:
                return None, "补件已撤回，审核结果不再送达"
            if row["状态"] != SUPPLEMENT_REVIEW_ACCEPTED:
                return None, "补件尚未提交审核，无法送达审核结果"
            row["状态"] = SUPPLEMENT_APPROVED
            row["审核结果"] = "审核通过"
            row["审核是否送达"] = True
            row["审核是否生效"] = True
            row["办理说明"] = "审核结果已送达并生效"
            self.notes(clearance_id).append(
                f"补件 {row['受理号']} 审核结果送达并生效"
            )
            return row, f"补件审核结果已送达：{row['受理号']}"

    def withdraw_supplement(
        self,
        clearance_id: int,
        supplement_id: int,
        reason: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        """撤回错件：审核结果暂留时撤回不生效，已生效时撤回形成“生效后撤回”。"""
        with self.lock:
            row = self._supplement(clearance_id, supplement_id)
            if row is None:
                return None, f"补件 {supplement_id} 不存在"
            if row["状态"] == SUPPLEMENT_WITHDRAWN:
                return None, "补件已撤回，无需重复撤回"

            effective_before = bool(row.get("审核是否生效"))
            row["错件"] = True
            row["状态"] = SUPPLEMENT_WITHDRAWN
            row["撤回结论"] = (
                CONCLUSION_EFFECTIVE_THEN_WITHDRAWN
                if effective_before
                else CONCLUSION_WITHDRAWN_BEFORE_EFFECTIVE
            )
            row["审核是否送达"] = False
            row["审核是否生效"] = False
            row["办理说明"] = row["撤回结论"]
            if reason:
                row["撤回原因"] = reason
            self.notes(clearance_id).append(
                f"补件 {row['受理号']} 已撤回：{row['撤回结论']}"
            )

            # 错件撤回后，占用该件的待执行放行申请一并撤销，不能完成正式放行。
            for release in self.releases(clearance_id):
                if release["状态"] == RELEASE_PENDING:
                    release["状态"] = RELEASE_REVOKED
                    release["放行说明"] = "错件撤回，原放行申请撤销，不能完成正式放行"
                    self.notes(clearance_id).append(
                        f"放行申请 {release['受理号']} 已撤销（错件撤回）"
                    )
            return row, f"补件已撤回：{row['撤回结论']}"

    # ------------------------------------------------------------ 放行申请
    def _clearance_for_port_call(self, port_call: dict[str, Any]) -> dict[str, Any] | None:
        voyage_id = str(port_call.get("航次编号", ""))
        port = str(port_call.get("挂靠港口", ""))
        candidates = [
            row for row in store.rows("clearance")
            if str(row.get("航次编号", "")) == voyage_id
            and row.get("status") != "已失效"
        ]
        if not candidates:
            return None
        for row in reversed(candidates):
            if str(row.get("申报港口", "")) == port:
                return row
        return None

    def _evaluate(self, clearance: dict[str, Any], port: str) -> tuple[bool, str]:
        # 补件都挂在同一张申报单下；审核结果暂留（已受理未送达）时，
        # 本港不可能完成正式放行，港口挂靠只能进入待执行。
        supplements = self.supplements(int(clearance["id"]))
        if not supplements:
            return True, ""
        held = [row for row in supplements if row["状态"] == SUPPLEMENT_REVIEW_ACCEPTED]
        if held:
            return False, (
                f"补件 {held[0]['受理号']} 审核结果暂留未送达，"
                "申报不能完成正式放行，先进入待执行"
            )
        valid = [
            row for row in supplements
            if row["状态"] == SUPPLEMENT_APPROVED
            and not row.get("错件")
            and str(row.get("适用港口", "")) == port
        ]
        if valid:
            return True, ""
        wrong_withdrawn = [
            row for row in supplements
            if row["状态"] == SUPPLEMENT_WITHDRAWN and row.get("错件")
        ]
        if wrong_withdrawn:
            return False, (
                f"错件 {wrong_withdrawn[-1]['受理号']} 已撤回，"
                "本港尚无生效的新证明，不能完成正式放行"
            )
        return False, "本港补件尚未审核通过，不能完成正式放行"

    def declare_departure(
        self,
        port_call: dict[str, Any],
    ) -> tuple[bool, str]:
        """港口挂靠申报离港：只有通关申报可以正式放行时才允许离港。"""
        with self.lock:
            clearance = self._clearance_for_port_call(port_call)
            if clearance is None:
                # 该航次/港口没有通关申报时保持原有流程，不额外拦截。
                return True, ""

            clearance_id = int(clearance["id"])
            receipt = boundary.receipt_for("clearance", clearance_id)
            port = str(port_call.get("挂靠港口", ""))
            allowed, reason = self._evaluate(clearance, port)

            releases = self.releases(clearance_id)
            granted = next(
                (row for row in reversed(releases)
                 if row["状态"] == RELEASE_GRANTED
                 and int(row.get("挂靠记录编号", 0)) == int(port_call["id"])),
                None,
            )
            if granted is not None:
                # 已经放行过的挂靠再次申报离港时复用原放行回执，不重复开申请。
                return True, f"放行申请 {granted['受理号']} 已放行"

            pending = next(
                (row for row in reversed(releases)
                 if row["状态"] == RELEASE_PENDING
                 and int(row.get("挂靠记录编号", 0)) == int(port_call["id"])),
                None,
            )

            if pending is None:
                seq, no = self._next("FX")
                prior = next(
                    (row for row in reversed(releases)
                     if int(row.get("挂靠记录编号", 0)) == int(port_call["id"])),
                    None,
                )
                release = {
                    "id": seq,
                    "受理号": no,
                    "挂靠记录编号": int(port_call["id"]),
                    "航次编号": str(port_call.get("航次编号", "")),
                    "挂靠港口": port,
                    "申报单编号": clearance_id,
                    "原受理号": receipt.no if receipt else "",
                    "状态": RELEASE_PENDING,
                    "是否已受理": "是" if allowed else "否",
                    "此前是否已受理": prior.get("是否已受理", "否") if prior else "否",
                    "原放行申请": prior["受理号"] if prior else "",
                    "放行说明": reason or "可以完成正式放行",
                    "办理序号": seq,
                }
                releases.append(release)
            else:
                release = pending
                release["放行说明"] = reason or "可以完成正式放行"

            if not allowed:
                self.notes(clearance_id).append(
                    f"放行申请 {release['受理号']} 进入待执行：{reason}"
                )
                return False, (
                    f"申报离港未完成：{reason}；放行申请 {release['受理号']} 已进入待执行"
                )

            release["状态"] = RELEASE_GRANTED
            release["是否已受理"] = "是"
            release["放行说明"] = "通关申报已放行，港口挂靠可以申报离港"
            self.notes(clearance_id).append(
                f"放行申请 {release['受理号']} 已放行，港口挂靠可申报离港"
            )
            return True, f"放行申请 {release['受理号']} 已放行"

    # ------------------------------------------------------------ 办理视图
    def workflow(self, clearance: dict[str, Any]) -> dict[str, Any]:
        clearance_id = int(clearance["id"])
        receipt = boundary.receipt_for("clearance", clearance_id)
        consumption = boundary.consumption_for("clearance", clearance_id)
        supplements = [dict(row) for row in self.supplements(clearance_id)]
        releases = [dict(row) for row in self.releases(clearance_id)]
        conclusions = [
            row["撤回结论"] for row in supplements
            if row["状态"] == SUPPLEMENT_WITHDRAWN and row.get("撤回结论")
        ]
        return {
            "模块": "clearance",
            "登记编号": clearance_id,
            "原受理号": receipt.no if receipt else "",
            "登记回执": receipt.as_dict() if receipt else None,
            "航次归属": consumption,
            "补件": supplements,
            "放行申请": releases,
            "错件结论": conclusions,
            "办理说明": list(self.notes(clearance_id)),
        }


workflow = ClearanceWorkflow()
