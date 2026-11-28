"""共用办理边界：集中登记表的航次引用、核验结果和受理回执。

航次编排和通关申报原本各自在 ``create_entry`` 里写了一遍引用检查与
失败回执。这里把“引用 → 核验结果 → 受理回执”收拢为一个办理边界：

* 各模块只提供本模块的必填字段、引用探针和落库动作；
* 边界统一生成核验结果和受理回执，失败文案仍由各模块给出前缀；
* 同一个办理请求号（request_id）只登记一次，响应丢失后重试会拿回
  已经受理的那一条记录，补件因此落在实际受理的申报名下；
* 航次登记结果记录船舶/航线归属快照，通关申报消费航次登记结果时
  核对的是快照和受理回执，不随航线后续停用而漂移。
"""
from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass, field
from typing import Any, Callable

from app.services.cross_module import (
    require_entity,
    route_confirmed,
    vessel_confirmed,
    voyage_exists,
)


def _fingerprint(values: dict[str, Any]) -> str:
    """把本次登记引用规范化，用于识别同一请求号下的重复提交。"""
    canonical = {
        str(key): str(value)
        for key, value in values.items()
        if key not in {"request_id", "办理请求号"} and value is not None
    }
    payload = json.dumps(canonical, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


@dataclass
class ReferenceCheck:
    """一次实际发生的引用核验；说明只对应本次检查到的引用。"""

    label: str
    module: str
    reference: str
    ok: bool
    message: str
    entry_id: int | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "核验对象": self.label,
            "引用模块": self.module,
            "引用编号": self.reference,
            "核验结果": "通过" if self.ok else "未通过",
            "说明": self.message,
            "登记编号": self.entry_id,
        }


@dataclass
class RegistrationReceipt:
    """受理回执：登记成功后签发的唯一凭证。"""

    no: str
    module: str
    entity: str
    entry_id: int
    request_id: str
    fingerprint: str
    accepted: bool
    seq: int
    message: str
    checks: list[ReferenceCheck] = field(default_factory=list)
    attribution: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "受理回执号": self.no,
            "业务模块": self.module,
            "业务对象": self.entity,
            "登记编号": self.entry_id,
            "办理请求号": self.request_id,
            "是否受理": self.accepted,
            "办理序号": self.seq,
            "办理说明": self.message,
            "核验记录": [check.as_dict() for check in self.checks],
            "引用归属": dict(self.attribution),
        }


@dataclass
class RegistrationOutcome:
    """一次登记办理的完整结果；对外仍由模块压回原有 (entry, message)。"""

    ok: bool
    message: str
    entry: dict[str, Any] | None = None
    missing: list[str] = field(default_factory=list)
    receipt: RegistrationReceipt | None = None
    checks: list[ReferenceCheck] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "message": self.message,
            "missing": list(self.missing),
            "entry": self.entry,
            "receipt": self.receipt.as_dict() if self.receipt else None,
            "checks": [check.as_dict() for check in self.checks],
        }


class RegistrationBoundary:
    """登记办理边界：串行化引用核验与落库，签发可核对的受理回执。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._seq = 0
        self._receipts: dict[str, RegistrationReceipt] = {}
        self._requests: dict[tuple[str, str], RegistrationOutcome] = {}
        self._attributions: dict[tuple[str, int], dict[str, Any]] = {}
        self._voyage_attributions: dict[int, dict[str, Any]] = {}
        self._consumptions: dict[tuple[str, int], dict[str, Any]] = {}
        self._by_entry: dict[tuple[str, int], RegistrationReceipt] = {}

    # ------------------------------------------------------------------ 基础
    @property
    def lock(self) -> threading.RLock:
        """供办理流程读取/写入边界状态时复用同一把锁。"""
        return self._lock

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    def _receipt_no(self, module: str, seq: int) -> str:
        prefix = {"voyage": "YC", "clearance": "SL"}.get(module, "DJ")
        return f"{prefix}-{seq:06d}"

    def receipt_for(self, module: str, entry_id: int) -> RegistrationReceipt | None:
        return self._by_entry.get((module, int(entry_id)))

    def request_outcome(self, module: str, request_id: str) -> RegistrationOutcome | None:
        return self._requests.get((module, request_id))

    def consumption_for(self, module: str, entry_id: int) -> dict[str, Any] | None:
        return self._consumptions.get((module, int(entry_id)))

    def voyage_attribution(self, voyage_id: int | str) -> dict[str, Any] | None:
        try:
            key = int(voyage_id)
        except (TypeError, ValueError):
            return None
        return self._voyage_attributions.get(key)

    # ------------------------------------------------------------ 引用核验器
    def status_reference(
        self,
        module: str,
        reference: str,
        expected: list[str],
        label: str,
    ) -> ReferenceCheck:
        """按状态核验一个引用（船舶、航线等），文案沿用原有跨模块函数。"""
        reference = str(reference or "")
        if module == "vessel":
            ok, message = vessel_confirmed(reference)
        elif module == "route":
            ok, message = route_confirmed(reference)
        else:
            entry = require_entity(module, reference)
            if entry is None:
                ok, message = False, f"{module} 记录 {reference} 不存在"
            elif entry.get("status") not in expected:
                ok, message = False, (
                    f"{module} 记录 {reference} 状态为「{entry.get('status', '')}」，"
                    f"要求是 {expected}"
                )
            else:
                ok, message = True, ""
        entry = require_entity(module, reference) if reference else None
        return ReferenceCheck(
            label=label,
            module=module,
            reference=reference,
            ok=ok,
            message=message,
            entry_id=int(entry["id"]) if entry else None,
        )

    def voyage_reference(
        self,
        voyage_id: str | int,
        *,
        expected_receipt_no: str = "",
        label: str = "航次",
    ) -> ReferenceCheck:
        """核验通关申报提交的航次引用，并核对航次登记归属。"""
        reference = str(voyage_id or "")
        ok, message = voyage_exists(reference)
        if not ok:
            return ReferenceCheck(
                label=label, module="voyage", reference=reference,
                ok=False, message=message,
            )
        voyage = require_entity("voyage", reference)
        voyage_id_int = int(voyage["id"])
        attribution = self._voyage_attributions.get(voyage_id_int)
        if attribution:
            if expected_receipt_no and expected_receipt_no != attribution.get("登记回执号"):
                return ReferenceCheck(
                    label=label, module="voyage", reference=reference, ok=False,
                    message=(
                        f"航次 {voyage_id_int} 的登记回执为"
                        f"「{attribution.get('登记回执号', '')}」，"
                        f"与提交的「{expected_receipt_no}」不一致"
                    ),
                    entry_id=voyage_id_int,
                )
            details = dict(attribution)
            details["归属核验"] = "通过（与航次登记回执一致）"
        else:
            # 示例数据或历史航次没有登记回执时，按现有航次档案核验。
            details = {
                "航次编号": voyage_id_int,
                "船舶编号": str(voyage.get("船舶编号", "")),
                "航线编号": str(voyage.get("航线编号", "")),
                "登记回执号": "",
                "登记时航线状态": "",
                "归属核验": "通过（按现有航次档案核验）",
            }
        return ReferenceCheck(
            label=label, module="voyage", reference=reference, ok=True,
            message="", entry_id=voyage_id_int, details=details,
        )

    # ------------------------------------------------------------------ 登记
    def register(
        self,
        *,
        module: str,
        entity: str,
        values: dict[str, Any],
        required_fields: list[str],
        checks: list[Callable[[], ReferenceCheck]] | None = None,
        persist: Callable[[], dict[str, Any]],
        failure_prefix: str = "",
        success_message: str,
        request_id: str | None = None,
        build_attribution: Callable[[dict[str, Any], RegistrationReceipt],
                                    dict[str, Any] | None] | None = None,
        on_persisted: Callable[[dict[str, Any], RegistrationReceipt,
                                list[ReferenceCheck]], None] | None = None,
    ) -> RegistrationOutcome:
        """在边界内完成一次登记：去重、核验引用、落库、签发回执。"""
        with self._lock:
            request_id = str(
                request_id or values.get("request_id") or values.get("办理请求号") or ""
            ).strip()
            fingerprint = _fingerprint(values)

            if request_id:
                cached = self._requests.get((module, request_id))
                if cached is not None:
                    if cached.receipt is None or cached.receipt.fingerprint == fingerprint:
                        # 响应丢失后的重试：拿回已经受理的同一条记录。
                        return cached
                    return RegistrationOutcome(
                        ok=False,
                        message=(
                            f"{failure_prefix}办理请求号「{request_id}」已用于其他"
                            f"{entity}引用，本次核验未生效"
                        ),
                    )

            missing = [
                field_name for field_name in required_fields
                if not str(values.get(field_name) or "").strip()
            ]
            if missing:
                # 未受理的请求不占用办理请求号，补正后可以用同一个请求号重试。
                return RegistrationOutcome(ok=False, message="", missing=missing)

            checked: list[ReferenceCheck] = []
            for probe in checks or []:
                result = probe()
                checked.append(result)
                if not result.ok:
                    return RegistrationOutcome(
                        ok=False,
                        message=f"{failure_prefix}{result.message}",
                        checks=checked,
                    )

            entry = persist()
            seq = self._next_seq()
            receipt = RegistrationReceipt(
                no=self._receipt_no(module, seq),
                module=module,
                entity=entity,
                entry_id=int(entry["id"]),
                request_id=request_id,
                fingerprint=fingerprint,
                accepted=True,
                seq=seq,
                message=success_message,
                checks=checked,
            )
            if build_attribution is not None:
                attribution = build_attribution(entry, receipt) or {}
                receipt.attribution = dict(attribution)
                if attribution:
                    self._attributions[(module, int(entry["id"]))] = dict(attribution)
                    if module == "voyage":
                        self._voyage_attributions[int(entry["id"])] = dict(attribution)
            self._receipts[receipt.no] = receipt
            self._by_entry[(module, int(entry["id"]))] = receipt

            if on_persisted is not None:
                on_persisted(entry, receipt, checked)

            outcome = RegistrationOutcome(
                ok=True,
                message=success_message,
                entry=entry,
                receipt=receipt,
                checks=checked,
            )
            if request_id:
                self._requests[(module, request_id)] = outcome
            return outcome

    def record_consumption(
        self,
        module: str,
        entry_id: int,
        attribution: dict[str, Any],
    ) -> None:
        with self._lock:
            self._consumptions[(module, int(entry_id))] = dict(attribution)


def build_voyage_attribution(
    entry: dict[str, Any],
    receipt: RegistrationReceipt,
) -> dict[str, Any]:
    """航次登记成功后固化船舶/航线归属，后续航线停用不影响已受理申报。"""
    vessel_id = str(entry.get("船舶编号", ""))
    route_id = str(entry.get("航线编号", ""))
    vessel = require_entity("vessel", vessel_id)
    route = require_entity("route", route_id)
    return {
        "航次编号": int(entry["id"]),
        "船舶编号": vessel_id,
        "船舶状态": str(vessel.get("status", "")) if vessel else "",
        "航线编号": route_id,
        "登记时航线状态": str(route.get("status", "")) if route else "",
        "登记回执号": receipt.no,
        "登记办理序号": receipt.seq,
    }


boundary = RegistrationBoundary()
