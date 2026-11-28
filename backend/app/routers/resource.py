"""统一资源接口：查询、导出、登记和动作按模块 key 分派到领域服务。"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.schemas import (
    ActionPayload,
    ActionResult,
    DeparturePayload,
    EntryPayload,
    PageResult,
    ReceiptResult,
    ReviewPayload,
    SupplementPayload,
    WithdrawPayload,
)
from app.services import service_for

router = APIRouter(prefix="/api", tags=["业务资源"])


def require_service(module: str):
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    return service


@router.get("/{module}", response_model=PageResult[dict])
def list_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> PageResult[dict]:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, total = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=page, size=size)
    return PageResult(items=items, total=total, page=page, size=size)


@router.get("/{module}/export")
def export_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, _ = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=1, size=1_000_000)
    output = io.StringIO()
    output.write("﻿")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", *service.LIST_FIELDS, "status"])
    for item in items:
        values = [item.get("id"), *(item.get(field, "") for field in service.LIST_FIELDS),
                  item.get("status", "")]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in values
        ])
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{module}.csv"'},
    )


@router.get("/{module}/{entry_id}", response_model=dict)
def get_entry(module: str, entry_id: int) -> dict[str, Any]:
    service = require_service(module)
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY} {entry_id} 不存在或已归档")
    return entry


@router.post("/{module}", response_model=ActionResult)
def create_entry(module: str, payload: EntryPayload, request: Request) -> ActionResult:
    service = require_service(module)
    values = dict(payload.values)
    # 办理请求号可以走请求体，也可以走标准幂等请求头；响应丢失后重试时，
    # 同一个请求号会拿回已经受理的那条记录。
    request_id = (
        payload.request_id
        or request.headers.get("Idempotency-Key")
        or request.headers.get("X-Request-Id")
        or ""
    ).strip()
    if request_id:
        values["request_id"] = request_id
    entry, problem = service.create_entry(values)
    if entry is None:
        # 领域服务返回必填字段列表或拒绝说明，原样压回原有回执格式。
        if isinstance(problem, list):
            return ActionResult(
                ok=False, message=f"缺少必填字段：{'、'.join(problem)}")
        return ActionResult(ok=False, message=str(problem))
    return ActionResult(
        ok=True, message=f"{service.ENTITY}已登记", entry=entry)


@router.get("/{module}/{entry_id}/receipt", response_model=ReceiptResult)
def get_receipt(module: str, entry_id: int) -> ReceiptResult:
    """登记受理回执：本次登记实际核验到的引用和固化的引用归属。"""
    require_service(module)
    from app.services.registration import boundary
    receipt = boundary.receipt_for(module, entry_id)
    if receipt is None:
        raise HTTPException(
            status_code=404, detail=f"登记编号 {entry_id} 没有受理回执")
    payload = receipt.as_dict()
    return ReceiptResult(
        receipt=payload, checks=payload.get("核验记录", []))


@router.post("/{module}/{entry_id}/actions", response_model=ActionResult)
def run_action(module: str, entry_id: int, payload: ActionPayload) -> ActionResult:
    service = require_service(module)
    entry, message = service.run_action(entry_id, payload.action.strip())
    return ActionResult(ok=entry is not None, message=message, entry=entry)


# ---------------------------------------------------------------- 通关办理
# 补件、审核、撤回和放行申请都挂在实际受理的申报单下，登记表的受理号不变。

@router.get("/clearance/{entry_id}/workflow", response_model=dict)
def clearance_workflow(entry_id: int) -> dict[str, Any]:
    service = require_service("clearance")
    view = service.workflow_view(entry_id)
    if view is None:
        raise HTTPException(status_code=404, detail=f"申报单 {entry_id} 不存在或已归档")
    return view


@router.post("/clearance/{entry_id}/supplements", response_model=ActionResult)
def submit_supplement(
    entry_id: int, payload: SupplementPayload, request: Request,
) -> ActionResult:
    service = require_service("clearance")
    values = dict(payload.values)
    if payload.material:
        values["证明材料"] = payload.material
    if payload.port:
        values["适用港口"] = payload.port
    if payload.source:
        values["材料来源"] = payload.source
    request_id = (
        payload.request_id
        or request.headers.get("Idempotency-Key")
        or ""
    ).strip()
    if request_id:
        values["request_id"] = request_id
    supplement, message = service.submit_supplement(entry_id, values)
    return ActionResult(ok=supplement is not None, message=message, entry=supplement)


@router.post(
    "/clearance/{entry_id}/supplements/{supplement_id}/review",
    response_model=ActionResult,
)
def review_supplement(
    entry_id: int, supplement_id: int, payload: ReviewPayload,
) -> ActionResult:
    service = require_service("clearance")
    if payload.deliver:
        supplement, message = service.deliver_review(entry_id, supplement_id)
    else:
        supplement, message = service.review_supplement(entry_id, supplement_id)
    return ActionResult(ok=supplement is not None, message=message, entry=supplement)


@router.post(
    "/clearance/{entry_id}/supplements/{supplement_id}/withdraw",
    response_model=ActionResult,
)
def withdraw_supplement(
    entry_id: int, supplement_id: int, payload: WithdrawPayload,
) -> ActionResult:
    service = require_service("clearance")
    supplement, message = service.withdraw_supplement(
        entry_id, supplement_id, payload.reason or "")
    return ActionResult(ok=supplement is not None, message=message, entry=supplement)


@router.post("/port_call/{entry_id}/departure", response_model=ActionResult)
def declare_departure(entry_id: int, payload: DeparturePayload) -> ActionResult:
    service = require_service("port_call")
    entry, message = service.run_action(entry_id, "申报离港")
    return ActionResult(ok=entry is not None, message=message, entry=entry)
