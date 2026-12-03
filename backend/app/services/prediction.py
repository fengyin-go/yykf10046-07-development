"""预测结果领域服务：低置信度自动标记人工复核；签收/回执/重试/补领委托 flow 流程。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.flow import flow_service
from app.store import store

# 预测工作台新增的申请流转动作（动作名与题目口径一致，另接受别名）
PRED_CLAIM_ACTIONS = {"签收", "执行签收", "领取签收", "领取", "执行器签收"}
PRED_SIGNOFF_ACTIONS = {"交回签收", "回交签收", "签收回传", "交回旧执行器签收"}
PRED_RECEIPT_ACTIONS = {"收件确认", "确认收件"}
PRED_RESULT_ACTIONS = {"结果回执", "迟到回执", "回传结果", "录入结果", "提交结果", "登记结果"}
PRED_RETRY_ACTIONS = {"重试原申请", "重试申请", "从工作台重试", "重试", "重新执行"}
PRED_RECLAIM_ACTIONS = {"补领核对", "值班补领", "补领", "补领原预测"}
PRED_RESTORE_ACTIONS = {"恢复旧工件", "恢复工件"}
PRED_FLOW_ACTIONS = (
    PRED_CLAIM_ACTIONS | PRED_SIGNOFF_ACTIONS | PRED_RECEIPT_ACTIONS
    | PRED_RESULT_ACTIONS | PRED_RETRY_ACTIONS | PRED_RECLAIM_ACTIONS
    | PRED_RESTORE_ACTIONS
)

# 携带案例正文/请求标识的通用登记，视为一笔预测入口申请而不是结果记录
FLOW_REQUEST_HINTS = ("案例正文", "正文", "case_text", "request_id", "请求标识", "申请编号")


class PredictionService(BaseModuleService):
    MODULE = "prediction"
    ENTITY = "预测结果"
    OPERATION_TERM = "确认预测"
    LIST_FIELDS = ["案例编号", "预测类别", "置信度", "模型版本", "登记编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["案例编号", "预测类别", "置信度"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认预测": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _check_confidence_threshold(self, confidence: float) -> bool:
        """检查置信度是否低于阈值，低于阈值需要人工复核。"""
        rules = store.rows("confidence")
        for rule in rules:
            if rule.get("status") == "已确认":
                threshold = float(rule.get("最低阈值", 50))
                if confidence < threshold:
                    return True
        return False

    def create_entry(self, values: dict[str, Any]):
        # 工作台/脚本用通用登记接口提交「预测申请」（带正文/请求标识，或只给
        # 案例与模型、尚无预测类别/置信度）时，改走转正交割流程的受理链路，
        # 冻结模型身份并生成申请单；带预测类别的仍是普通预测结果登记。
        if isinstance(values, dict):
            explicit_hint = any(values.get(key) not in (None, "") for key in FLOW_REQUEST_HINTS)
            looks_like_application = (
                not str(values.get("预测类别") or "").strip()
                and not str(values.get("置信度") or "").strip()
                and (str(values.get("案例编号") or "").strip() or str(values.get("模型版本") or "").strip())
            )
            if explicit_hint or looks_like_application:
                result = flow_service.accept_order(values)
                if result.get("ok"):
                    return result["order"], [], None
                return None, [], result.get("message", "预测申请受理失败")
        return super().create_entry(values)

    @staticmethod
    def _order_ref_for_row(entry_id: int) -> str | int:
        row = store.find("prediction", entry_id) or {}
        return (
            row.get("申请编号")
            or row.get("flow_order_no")
            or row.get("登记编号")
            or entry_id
        )

    def run_action(self, entry_id: int, action: str, payload: Any = None):
        if action in PRED_FLOW_ACTIONS:
            data = payload.model_dump() if hasattr(payload, "model_dump") else (payload or {})
            ref = data.get("申请编号") or data.get("order_no") or self._order_ref_for_row(entry_id)
            if action in PRED_CLAIM_ACTIONS:
                result = flow_service.claim_order(ref, data)
            elif action in PRED_SIGNOFF_ACTIONS:
                result = flow_service.return_signoff(ref, data)
            elif action in PRED_RECEIPT_ACTIONS:
                result = flow_service.confirm_receipt(ref, data)
            elif action in PRED_RESULT_ACTIONS:
                result = flow_service.submit_result(ref, data)
            elif action in PRED_RETRY_ACTIONS:
                result = flow_service.retry_order(ref, data)
            elif action in PRED_RECLAIM_ACTIONS:
                result = flow_service.reclaim_check(ref, data)
            else:
                result = flow_service.restore_artifact(ref, data)
            entry = store.find(self.MODULE, entry_id) if result.get("ok") else None
            # 流转动作的主对象是 flow_order；回传申请单作为 entry，方便前端直接展示
            flow_entry = result.get("order") if result.get("ok") else None
            return flow_entry or entry, result.get("message", "操作完成"), {"flow": result}
        return super().run_action(entry_id, action, payload)

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        if target == "已确认":
            conf = float(entry.get("置信度", 100) or 100)
            if self._check_confidence_threshold(conf):
                entry["abnormal"] = True
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        return entry, f"{self.ENTITY}已{action}"
