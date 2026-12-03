"""试放转正 / 推理生效交割 / 预测签收恢复 / 复核闸门 的专用接口。

所有业务判断都在 app.services.flow.FlowService；路由只做参数透传。
接口沿用工作台约定：业务拒绝也返回 200 + {"ok": false, "message": ...}，
资源不存在返回 404。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, HTTPException

from app.services.flow import flow_service

router = APIRouter(prefix="/api/flow", tags=["转正交割流程"])


def _body(payload: dict[str, Any] | None) -> dict[str, Any]:
    return payload if isinstance(payload, dict) else {}


# ---------------------------------------------------------------------------
# 模型版本与转正交割
# ---------------------------------------------------------------------------

@router.get("/versions")
def list_versions() -> dict[str, Any]:
    return {"ok": True, "items": flow_service.list_versions(), "total": len(flow_service.list_versions())}


@router.post("/versions")
def register_version(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return flow_service.register_version(_body(payload))


@router.post("/versions/{ref}/activate")
def activate_version(ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return flow_service.activate_version(ref, _body(payload))


@router.post("/versions/{ref}/promote")
def promote_version(ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """发布负责人选择 v2 发起试放转正，返回推理生效交割单。"""
    return flow_service.promote(ref, _body(payload))


@router.post("/versions/{ref}/recycle")
def recycle_version(ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """请求回收旧版 v1，旧在途申请随之登记待处理原因。"""
    return flow_service.recycle_version(ref, _body(payload))


@router.post("/recycles/{ref}/complete")
def complete_recycle(ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return flow_service.complete_recycle(ref, _body(payload))


@router.get("/notes")
def list_notes() -> dict[str, Any]:
    notes = flow_service.list_notes()
    return {"ok": True, "items": notes, "total": len(notes)}


@router.get("/notes/{ref}")
def get_note(ref: str) -> dict[str, Any]:
    note = flow_service.get_note(ref)
    if note is None:
        raise HTTPException(status_code=404, detail=f"交割单 {ref} 不存在")
    return {"ok": True, "note": note}


@router.post("/notes/{ref}/approve")
def approve_note(ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """审批人确认 v2 转正（两次预测之间完成切换）。"""
    return flow_service.approve_note(ref, _body(payload))


# ---------------------------------------------------------------------------
# 预测申请：受理 / 签收 / 回执 / 重试 / 补领
# ---------------------------------------------------------------------------

@router.get("/orders")
def list_orders(
    status: str | None = None,
    model: str | None = None,
    keyword: str | None = None,
) -> dict[str, Any]:
    items = flow_service.list_orders(status=status, model=model, keyword=keyword)
    return {"ok": True, "items": [flow_service.order_summary(o) for o in items],
            "total": len(items)}


@router.post("/orders")
def accept_order(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """预测入口受理一笔申请；自动路由到当前生效模型并冻结版本身份。"""
    return flow_service.accept_order(_body(payload))


@router.get("/orders/{ref}")
def get_order(ref: str) -> dict[str, Any]:
    order = flow_service.get_order(ref)
    if order is None:
        raise HTTPException(status_code=404, detail=f"预测申请 {ref} 不存在")
    decision, checks = flow_service._reclaim_decision(order)
    return {"ok": True, "order": order, "summary": flow_service.order_summary(order),
            "reclaim_decision": decision, "reclaim_checks": checks}


@router.post("/orders/{ref}/claim")
def claim_order(ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return flow_service.claim_order(ref, _body(payload))


@router.post("/orders/{ref}/signoff")
def return_signoff(ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """断线恢复时交回旧执行器的原始签收。"""
    return flow_service.return_signoff(ref, _body(payload))


@router.post("/orders/{ref}/receipt")
def confirm_receipt(ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return flow_service.confirm_receipt(ref, _body(payload))


@router.post("/orders/{ref}/result")
def submit_result(ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """结果回执（含 v1 迟到回执），按原申请与原签收归因。"""
    return flow_service.submit_result(ref, _body(payload))


@router.post("/callbacks/result")
def result_callback(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """回执入口：按申请号/签收号/案例编号/正文定位，同正文多单时拒绝猜测。"""
    return flow_service.callback_ingress(_body(payload))


@router.post("/orders/{ref}/retry")
def retry_order(ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """从工作台重试原申请：幂等，只允许一次有效执行。"""
    return flow_service.retry_order(ref, _body(payload))


@router.post("/orders/{ref}/reclaim")
def reclaim_order(ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """值班人补领核对：返回 可继续 / 等回执 / 恢复旧工件。"""
    return flow_service.reclaim_check(ref, _body(payload))


@router.post("/orders/{ref}/restore")
def restore_artifact(ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """按原签收恢复旧工件与原请求归因。"""
    return flow_service.restore_artifact(ref, _body(payload))


# ---------------------------------------------------------------------------
# 人工复核
# ---------------------------------------------------------------------------

@router.get("/reviews")
def list_reviews() -> dict[str, Any]:
    items = flow_service.list_reviews()
    return {"ok": True, "items": items, "total": len(items)}


@router.post("/reviews")
def create_review(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    """为一份真正受理且有结果的预测发起复核，快照版本与实际类目。"""
    return flow_service.create_review(_body(payload))


@router.post("/reviews/{ref}/confirm")
def confirm_review(ref: str, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    return flow_service.confirm_review(ref, _body(payload))


# ---------------------------------------------------------------------------
# 事件账本
# ---------------------------------------------------------------------------

@router.get("/events")
def list_events(order: str | None = None) -> dict[str, Any]:
    items = flow_service.list_events(order)
    return {"ok": True, "items": items, "total": len(items)}
