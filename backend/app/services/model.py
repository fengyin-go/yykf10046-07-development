"""模型版本领域服务：字段、状态和动作来自业务配置，转正交割流程委托 flow 服务。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.flow import (
    LC_PROMOTED,
    LC_RECYCLED,
    ROLE_EFFECTIVE,
    ROLE_RETIRED,
    flow_service,
    normalize_lifecycle,
    normalize_role,
)
from app.store import store

# 模型版本工作台新增的转正交割动作（中文动作名与题目口径一致，另接受别名）
MODEL_PROMOTE_ACTIONS = {"试放转正", "发起转正", "申请转正", "转正", "试放"}
MODEL_APPROVE_ACTIONS = {"确认转正", "审批确认", "审批通过", "确认v2转正", "批准转正", "审批"}
MODEL_RECYCLE_ACTIONS = {"请求回收", "回收v1", "回收版本", "申请回收", "请求回收v1", "回收旧版"}
MODEL_COMPLETE_ACTIONS = {"完成回收", "卸下版本", "回收完成", "完成切换", "切换完成"}
MODEL_FLOW_ACTIONS = (
    MODEL_PROMOTE_ACTIONS | MODEL_APPROVE_ACTIONS | MODEL_RECYCLE_ACTIONS | MODEL_COMPLETE_ACTIONS
)


class ModelService(BaseModuleService):
    MODULE = "model"
    ENTITY = "模型版本"
    OPERATION_TERM = "确认模型"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "版本号", "训练日期", "训练样本数", "准确率", "登记编号", "负责人", "附注",
        "流转状态", "版本角色", "模型标识", "工件标识", "默认执行器",
    ]
    REQUIRED_FIELDS = ["版本号", "训练日期", "训练样本数"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认模型": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super()._create_entry(values)
        if entry is None:
            return entry, missing
        lifecycle_raw = (
            values.get("流转状态") or values.get("lifecycle") or values.get("版本状态")
            or values.get("status") or values.get("状态")
        )
        lifecycle = normalize_lifecycle(lifecycle_raw)
        role = normalize_role(
            values.get("版本角色") or values.get("角色") or values.get("role"), lifecycle)
        entry["流转状态"] = lifecycle
        entry["版本角色"] = role
        entry["模型标识"] = str(values.get("模型标识") or values.get("model_code") or entry.get("登记编号") or "").strip()
        entry["工件标识"] = str(values.get("工件标识") or values.get("artifact_id") or f"artifacts/models/{entry.get('版本号')}/current").strip()
        entry["默认执行器"] = str(values.get("默认执行器") or values.get("执行器") or f"executor-{entry.get('版本号')}").strip()
        # 场景化登记时直接把通用状态同步成流转状态，便于列表/查单核对
        if values.get("流转状态") or values.get("lifecycle") or values.get("版本角色") or values.get("角色"):
            entry["status"] = lifecycle
            entry["pending"] = lifecycle not in ("转正", "切换完成", "已回收")
        if role == "当前生效":
            rows = store.rows(self.MODULE)
            for other in rows:
                if other is not entry and other.get("id") != entry.get("id") and other.get("版本角色") == "当前生效":
                    other["版本角色"] = "旧版"
        return entry, []

    def _run_action(self, entry_id: int, action: str):
        # 通用确认/撤回动作与转正流转状态对齐：在共享工作台点「确认模型」
        # 同样把版本置为当前生效；「撤回记录」视为该版本退出可用。
        entry, message = super()._run_action(entry_id, action)
        if entry is None:
            return entry, message
        if action == "确认模型":
            entry["流转状态"] = LC_PROMOTED
            entry["版本角色"] = ROLE_EFFECTIVE
            rows = store.rows(self.MODULE)
            for other in rows:
                if other is not entry and other.get("id") != entry.get("id") and other.get("版本角色") == ROLE_EFFECTIVE:
                    other["版本角色"] = "旧版"
        elif action == "撤回记录":
            entry["流转状态"] = LC_RECYCLED
            entry["版本角色"] = ROLE_RETIRED
        return entry, message

    def run_action(self, entry_id: int, action: str, payload: Any = None):
        if action in MODEL_FLOW_ACTIONS:
            data = payload.model_dump() if hasattr(payload, "model_dump") else (payload or {})
            if action in MODEL_PROMOTE_ACTIONS:
                result = flow_service.promote(entry_id, data)
            elif action in MODEL_APPROVE_ACTIONS:
                row = store.find(self.MODULE, entry_id) or {}
                ref = data.get("note_no") or data.get("交割单号") or row.get("转正交割单") or entry_id
                result = flow_service.approve_note(ref, data)
            elif action in MODEL_RECYCLE_ACTIONS:
                result = flow_service.recycle_version(entry_id, data)
            else:
                ref = data.get("recycle_no") or data.get("回收单号") or entry_id
                result = flow_service.complete_recycle(ref, data)
            entry = store.find(self.MODULE, entry_id) if result.get("ok") else None
            return entry, result.get("message", "操作完成"), {"flow": result}
        return super().run_action(entry_id, action, payload)
