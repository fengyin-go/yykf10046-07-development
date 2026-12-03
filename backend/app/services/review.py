"""人工复核领域服务：复核确认后最终类别回写关联预测。

转正交割流程产生的复核单带有「申请编号」与版本/类目快照，其创建与确认
委托 flow_service 做受理结果闸门校验；普通示例复核仍走基类状态流转。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.flow import flow_service
from app.store import store

REVIEW_CONFIRM_ACTIONS = {"确认复核", "复核确认"}


class ReviewService(BaseModuleService):
    MODULE = "review"
    ENTITY = "人工复核"
    OPERATION_TERM = "确认复核"
    LIST_FIELDS = ["预测编号", "复核人员", "复核意见", "最终类别", "登记编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["预测编号", "复核人员", "复核意见"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认复核": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def find_prediction(self, pred_id: str) -> dict[str, Any] | None:
        """按案例编号/申请编号查找关联预测记录（含转正流程投影）。"""
        for row in store.rows("prediction"):
            if str(row.get("案例编号", "")) == pred_id or str(row.get("登记编号", "")) == pred_id:
                return row
        order = flow_service.get_order(pred_id)
        if order is not None:
            return {"案例编号": order.get("案例编号"), "登记编号": order.get("申请编号"),
                    "预测类别": (order.get("结果") or {}).get("预测类别", ""),
                    "模型版本": order.get("模型版本")}
        return None

    def create_entry(self, values: dict[str, Any]):
        """通用复核登记若指向转正流程申请单，则走带受理闸门的复核创建。"""
        if isinstance(values, dict):
            ref = str(values.get("申请编号") or values.get("flow_order_no") or values.get("预测编号") or "").strip()
            if ref and flow_service.get_order(ref) is not None:
                result = flow_service.create_review(values)
                if result.get("ok"):
                    return result["review"], [], None
                return None, [], result.get("message", "复核发起失败")
        return super().create_entry(values)

    def run_action(self, entry_id: int, action: str, payload: Any = None):
        if action in REVIEW_CONFIRM_ACTIONS:
            row = store.find(self.MODULE, entry_id)
            if row is not None and (row.get("申请编号") or row.get("flow_order_no")
                                   or flow_service.get_order(str(row.get("预测编号", ""))) is not None):
                data = payload.model_dump() if hasattr(payload, "model_dump") else (payload or {})
                ref = row.get("登记编号") or entry_id
                result = flow_service.confirm_review(ref, data)
                review = store.find(self.MODULE, entry_id) if result.get("ok") else None
                return review, result.get("message", "复核已确认"), {"flow": result}
        return super().run_action(entry_id, action, payload)

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        if target == "已确认":
            pred = self.find_prediction(str(entry.get("预测编号", "")))
            if pred is None:
                return None, f"未找到预测编号 {entry.get('预测编号')} 的关联预测"
            pred["status"] = "已确认"
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"
