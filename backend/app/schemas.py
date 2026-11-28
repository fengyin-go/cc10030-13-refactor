"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class ReceiptResult(BaseModel):
    """受理回执查询；登记接口本身仍返回原有 ok / message / entry。"""

    receipt: dict[str, Any]
    checks: list[dict[str, Any]]


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None
    # 办理请求号：响应丢失后重试同一个请求号会拿回已经受理的那条记录。
    request_id: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None


class SupplementPayload(BaseModel):
    """补件登记：材料始终挂在原受理号下，不另开申报名。"""

    values: dict[str, Any] = Field(default_factory=dict)
    material: str | None = None
    port: str | None = None
    source: str | None = None
    request_id: str | None = None


class ReviewPayload(BaseModel):
    """补件审核：默认提交后暂留审核结果，送达后才生效。"""

    deliver: bool = False
    remark: str | None = None


class WithdrawPayload(BaseModel):
    reason: str | None = None
    remark: str | None = None


class DeparturePayload(BaseModel):
    remark: str | None = None
