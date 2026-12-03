"""试放转正与推理生效交割领域服务。

把「模型版本 → 预测入口」的交割做成一条可核对的状态链：

* 模型版本：试放 → 转正审批中 → 转正（生效）→ 切换完成；旧版走 回收中 → 已回收。
* 预测申请：受理时冻结当时路由的模型身份（版本/标识/工件），执行器一次签收
  形成唯一有效执行；收件/结果回执按申请单与签收号归因，迟到回执只落回原申请。
* 推理生效交割单：关联两版模型涉及的全部已受理预测，按生效时刻区分
  「在途（旧版实际使用）」与「新接（转正后使用 v2）」。
* 值班补领核对给出 可继续 / 等回执 / 恢复旧工件 三种结论；人工复核只接受
  真正受理且有结果的申请，并快照版本与实际类目。

所有状态都落在 store 的 JSON 集合里，跨集合写入由 store.write_all 保证原子。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.store import store

MODEL_COLLECTION = "model"
PREDICTION_COLLECTION = "prediction"
ORDER_COLLECTION = "flow_order"
NOTE_COLLECTION = "flow_note"
EVENT_COLLECTION = "flow_event"
RECYCLE_COLLECTION = "flow_recycle"
REVIEW_COLLECTION = "review"

ALL_COLLECTIONS = [
    MODEL_COLLECTION,
    PREDICTION_COLLECTION,
    ORDER_COLLECTION,
    NOTE_COLLECTION,
    EVENT_COLLECTION,
    RECYCLE_COLLECTION,
    REVIEW_COLLECTION,
]

# 模型流转状态（题目约定的三个主状态 + 审批/回收分支）
LC_TRIAL = "试放"
LC_PROMOTING = "转正审批中"
LC_PROMOTED = "转正"
LC_SWITCHED = "切换完成"
LC_RECYCLING = "回收中"
LC_RECYCLED = "已回收"

ROLE_EFFECTIVE = "当前生效"
ROLE_TRIAL = "试放"
ROLE_OLD = "旧版"
ROLE_RETIRED = "已回收"

# 申请单阶段码 -> 中文状态
PHASE_LABELS = {
    "accepted": "已受理",
    "waiting": "等待回执",
    "has_result": "已有结果",
    "reviewing": "复核中",
    "reviewed": "已复核",
    "conflict": "冲突待恢复",
    "dispatched": "已派发",
}

DECISION_CONTINUE = "可继续"
DECISION_WAIT = "等回执"
DECISION_RESTORE = "恢复旧工件"


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------

def _s(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _pick(data: Any, *keys: str, default: Any = "") -> Any:
    """按中英文别名从请求体取第一个非空值；兼容 ActionPayload 的 values/data。"""
    if not isinstance(data, dict):
        return default
    for key in keys:
        value = data.get(key)
        if value not in (None, ""):
            return value
    for nested in ("values", "data"):
        nested_data = data.get(nested)
        if isinstance(nested_data, dict):
            for key in keys:
                value = nested_data.get(key)
                if value not in (None, ""):
                    return value
    return default


def now_ts() -> str:
    return datetime.now().isoformat(timespec="microseconds")


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0) or 0) for row in rows), default=0) + 1


def _biz_no(prefix: str, rows: list[dict[str, Any]], field: str) -> str:
    today = datetime.now().strftime("%Y%m%d")
    prefix_full = f"{prefix}-{today}-"
    seq = 1
    for row in rows:
        value = _s(row.get(field))
        if value.startswith(prefix_full):
            tail = value[len(prefix_full):]
            try:
                seq = max(seq, int(tail) + 1)
            except ValueError:
                continue
    return f"{prefix_full}{seq:04d}"


def normalize_lifecycle(value: Any) -> str:
    mapping = {
        "试放": LC_TRIAL, "试放中": LC_TRIAL, "trial": LC_TRIAL,
        "canary": LC_TRIAL, "灰度": LC_TRIAL, "草稿": LC_TRIAL,
        "转正审批中": LC_PROMOTING, "审批中": LC_PROMOTING,
        "待审批": LC_PROMOTING, "promoting": LC_PROMOTING,
        "转正": LC_PROMOTED, "已转正": LC_PROMOTED, "生效中": LC_PROMOTED,
        "已确认": LC_PROMOTED, "effective": LC_PROMOTED, "promoted": LC_PROMOTED,
        "切换完成": LC_SWITCHED, "已切换": LC_SWITCHED, "switch_completed": LC_SWITCHED,
        "回收中": LC_RECYCLING, "卸下中": LC_RECYCLING, "recycling": LC_RECYCLING,
        "已回收": LC_RECYCLED, "已卸下": LC_RECYCLED, "recycled": LC_RECYCLED,
        "已撤回": LC_RECYCLED, "retired": LC_RECYCLED,
    }
    text = _s(value)
    return mapping.get(text, text or LC_TRIAL)


def normalize_role(role: Any, lifecycle: str) -> str:
    text = _s(role)
    if text in ("当前生效", "生效", "生效中", "正式", "生产", "effective", "active"):
        return ROLE_EFFECTIVE
    if text in ("试放", "trial", "canary"):
        return ROLE_TRIAL
    if text in ("旧版", "旧版本", "previous", "retiring"):
        return ROLE_OLD
    if text in ("已回收", "已卸下", "retired"):
        return ROLE_RETIRED
    if lifecycle in (LC_PROMOTED, LC_SWITCHED):
        return ROLE_EFFECTIVE
    if lifecycle in (LC_RECYCLING, LC_RECYCLED):
        return ROLE_OLD
    return ROLE_TRIAL


def _find_by_ref(rows: list[dict[str, Any]], ref: Any, fields: tuple[str, ...]) -> dict[str, Any] | None:
    if ref is None:
        return None
    text = _s(ref)
    if text.isdigit():
        for row in rows:
            if int(row.get("id", -1)) == int(text):
                return row
    for field in fields:
        for row in rows:
            if _s(row.get(field)) and _s(row.get(field)) == text:
                return row
    # 宽松匹配：版本号 / 单号包含引用
    for field in fields:
        for row in rows:
            value = _s(row.get(field))
            if value and (text in value or value in text):
                return row
    return None


def _timeline(record: dict[str, Any], event: str, detail: str, operator: str = "") -> None:
    record.setdefault("时间线", []).append(
        {"时间": now_ts(), "事件": event, "说明": detail, "操作人": operator}
    )


class FlowService:
    """转正交割流程的唯一领域入口；路由与旧模块动作都分派到这里。"""

    # ------------------------------------------------------------------
    # 只读查询
    # ------------------------------------------------------------------
    def list_versions(self) -> list[dict[str, Any]]:
        return store.rows(MODEL_COLLECTION)

    def list_orders(self, *, status: str | None = None, model: str | None = None,
                    keyword: str | None = None) -> list[dict[str, Any]]:
        rows = list(store.rows(ORDER_COLLECTION))
        if status:
            rows = [r for r in rows if r.get("阶段") == status or r.get("流转状态") == status or r.get("status") == status]
        if model:
            needle = _s(model).casefold()
            rows = [r for r in rows if needle in _s(r.get("模型版本")).casefold()
                    or needle in _s(r.get("模型标识")).casefold()]
        if keyword:
            needle = keyword.casefold()
            rows = [
                r for r in rows
                if needle in _s(r.get("申请编号")).casefold()
                or needle in _s(r.get("案例编号")).casefold()
                or needle in _s(r.get("案例正文")).casefold()
            ]
        return rows

    def get_order(self, ref: Any) -> dict[str, Any] | None:
        return _find_by_ref(
            store.rows(ORDER_COLLECTION), ref,
            ("申请编号", "请求标识", "order_no", "登记编号"),
        )

    def list_notes(self) -> list[dict[str, Any]]:
        notes = list(store.rows(NOTE_COLLECTION))
        orders = store.rows(ORDER_COLLECTION)
        return [self.note_view(note, orders) for note in notes]

    def get_note(self, ref: Any) -> dict[str, Any] | None:
        note = _find_by_ref(store.rows(NOTE_COLLECTION), ref, ("交割单号", "note_no"))
        if note is None:
            return None
        return self.note_view(note, store.rows(ORDER_COLLECTION))

    def list_reviews(self) -> list[dict[str, Any]]:
        return [r for r in store.rows(REVIEW_COLLECTION) if r.get("申请编号") or r.get("flow_order_no")]

    def list_events(self, order_ref: str | None = None) -> list[dict[str, Any]]:
        events = list(store.rows(EVENT_COLLECTION))
        if order_ref:
            order = self.get_order(order_ref)
            refs = {_s(order.get("申请编号")) if order else _s(order_ref), _s(order_ref)}
            events = [e for e in events if _s(e.get("关联对象")) in refs or _s(e.get("关联申请")) in refs]
        return sorted(events, key=lambda e: _s(e.get("时间")))

    # ------------------------------------------------------------------
    # 视图装配
    # ------------------------------------------------------------------
    @staticmethod
    def order_summary(order: dict[str, Any]) -> dict[str, Any]:
        signoff = order.get("签收") or {}
        result = order.get("结果") or {}
        return {
            "id": order.get("id"),
            "申请编号": order.get("申请编号"),
            "请求标识": order.get("请求标识"),
            "案例编号": order.get("案例编号"),
            "案例正文": order.get("案例正文", ""),
            "模型版本": order.get("模型版本"),
            "模型标识": order.get("模型标识"),
            "工件标识": order.get("工件标识"),
            "阶段": order.get("阶段"),
            "流转状态": order.get("流转状态"),
            "status": order.get("status"),
            "签收状态": order.get("签收状态", "未签收"),
            "签收号": signoff.get("签收号", ""),
            "签收模型": signoff.get("模型版本", ""),
            "签收工件": signoff.get("工件标识", ""),
            "签收时间": signoff.get("签收时间", ""),
            "有结果": bool(result),
            "预测类别": result.get("预测类别", ""),
            "置信度": result.get("置信度", ""),
            "回执模型": result.get("模型版本", ""),
            "回执工件": result.get("工件标识", ""),
            "回执时间": result.get("回执时间", ""),
            "待处理原因": order.get("待处理原因", ""),
            "受理时间": order.get("受理时间", ""),
            "补领核对": order.get("补领核对"),
        }

    def note_view(self, note: dict[str, Any], orders: list[dict[str, Any]]) -> dict[str, Any]:
        """交割单视图：按生效时刻把关联申请分成 在途 / 新接 两桶。"""
        old_version = _s(note.get("原版本"))
        new_version = _s(note.get("转正版本"))
        effective_at = _s(note.get("生效时间") or note.get("发起时间"))
        in_flight: list[dict[str, Any]] = []
        new_accepted: list[dict[str, Any]] = []
        for order in orders:
            version = _s(order.get("模型版本"))
            if version not in {old_version, new_version}:
                continue
            summary = self.order_summary(order)
            is_new = (
                note.get("状态") in ("已生效", "切换完成")
                and _s(order.get("受理时间")) >= _s(note.get("生效时间"))
                and version == new_version
            )
            if is_new:
                new_accepted.append(summary)
            else:
                in_flight.append(summary)
        view = dict(note)
        view["交割单编号"] = note.get("交割单号")
        view["在途预测"] = in_flight
        view["新接预测"] = new_accepted
        view["在途数量"] = len(in_flight)
        view["新接数量"] = len(new_accepted)
        view["关联申请编号"] = [item["申请编号"] for item in in_flight + new_accepted]
        view["在途模型分布"] = self._model_distribution(in_flight)
        view["新接模型分布"] = self._model_distribution(new_accepted)
        return view

    @staticmethod
    def _model_distribution(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        counts: dict[str, int] = {}
        for item in items:
            key = f"{item.get('模型版本')}（{item.get('模型标识') or '—'}）"
            counts[key] = counts.get(key, 0) + 1
        return [{"模型": key, "笔数": count} for key, count in counts.items()]

    # ------------------------------------------------------------------
    # 模型版本登记 / 生效
    # ------------------------------------------------------------------
    def register_version(self, payload: dict[str, Any]) -> dict[str, Any]:
        version = _s(_pick(payload, "版本号", "version", "version_no", "模型版本"))
        if not version:
            return {"ok": False, "code": "MISSING_VERSION", "message": "缺少版本号（例如 v1、v2）"}
        lifecycle = normalize_lifecycle(_pick(payload, "流转状态", "lifecycle", "版本状态", default=LC_TRIAL))
        role = normalize_role(_pick(payload, "版本角色", "角色", "role"), lifecycle)
        operator = _s(_pick(payload, "负责人", "发布负责人", "operator", "owner")) or "发布负责人"
        with store.write_all(ALL_COLLECTIONS) as snap:
            models = snap[MODEL_COLLECTION]
            code = _s(_pick(payload, "模型标识", "model_code", "登记编号")) or f"MODEL-{version.upper()}"
            row = next(
                (m for m in models
                 if _s(m.get("版本号")) == version
                 or (_s(m.get("模型标识")) and _s(m.get("模型标识")) == code)),
                None,
            )
            created = row is None
            if created:
                row = {"id": _next_id(models)}
                models.append(row)
            artifact = _s(_pick(payload, "工件标识", "artifact_id", "artifact")) or f"artifacts/models/{version}/current"
            executor = _s(_pick(payload, "默认执行器", "执行器", "executor")) or f"executor-{version}"
            row.update({
                "版本号": version,
                "模型标识": code,
                "登记编号": _s(row.get("登记编号")) or code,
                "工件标识": artifact,
                "默认执行器": executor,
                "负责人": operator,
                "训练日期": _s(_pick(payload, "训练日期", "train_date")) or _s(row.get("训练日期")),
                "训练样本数": _s(_pick(payload, "训练样本数", "train_samples")) or _s(row.get("训练样本数")),
                "准确率": _s(_pick(payload, "准确率", "accuracy")) or _s(row.get("准确率")),
                "附注": _s(_pick(payload, "附注", "remark")) or _s(row.get("附注")),
                "流转状态": lifecycle,
                "版本角色": role,
                "pending": lifecycle not in (LC_PROMOTED, LC_SWITCHED, LC_RECYCLED),
                "abnormal": False,
            })
            if role == ROLE_EFFECTIVE:
                for other in models:
                    if other is not row and _s(other.get("版本角色")) == ROLE_EFFECTIVE:
                        other["版本角色"] = ROLE_OLD
            self._event(snap, "版本登记", f"模型版本 {version}（{code}，工件 {artifact}）登记，流转状态={lifecycle}，角色={role}", operator, code)
        return {
            "ok": True, "created": created,
            "message": f"模型版本 {version} 已登记，当前流转状态为「{lifecycle}」",
            "version": row,
        }

    def activate_version(self, ref: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        operator = _s(_pick(payload, "操作人", "operator", "负责人")) or "发布负责人"
        with store.write_all(ALL_COLLECTIONS) as snap:
            models = snap[MODEL_COLLECTION]
            row = _find_by_ref(models, ref, ("版本号", "模型标识", "登记编号", "工件标识"))
            if row is None:
                return {"ok": False, "code": "MODEL_NOT_FOUND", "message": f"模型版本 {ref} 不存在"}
            row["版本角色"] = ROLE_EFFECTIVE
            if normalize_lifecycle(row.get("流转状态")) in (LC_TRIAL, LC_PROMOTING):
                row["流转状态"] = LC_PROMOTED
            for other in models:
                if other is not row and _s(other.get("版本角色")) == ROLE_EFFECTIVE:
                    other["版本角色"] = ROLE_OLD
            self._event(snap, "设为生效", f"{operator} 将 {row.get('版本号')} 设为预测入口当前生效模型", operator, _s(row.get("模型标识")))
            return {"ok": True, "message": f"{row.get('版本号')} 已设为当前生效模型", "version": row}

    # ------------------------------------------------------------------
    # 试放转正 → 交割单 → 审批确认
    # ------------------------------------------------------------------
    def promote(self, ref: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        operator = _s(_pick(payload, "发布负责人", "operator", "actor", "负责人")) or "发布负责人"
        remark = _s(_pick(payload, "备注", "remark"))
        with store.write_all(ALL_COLLECTIONS) as snap:
            models = snap[MODEL_COLLECTION]
            notes = snap[NOTE_COLLECTION]
            orders = snap[ORDER_COLLECTION]
            version = _find_by_ref(models, ref, ("版本号", "模型标识", "登记编号", "工件标识"))
            if version is None:
                return {"ok": False, "code": "MODEL_NOT_FOUND", "message": f"模型版本 {ref} 不存在，无法发起试放转正"}
            version_no = _s(version.get("版本号"))
            lifecycle = normalize_lifecycle(version.get("流转状态"))
            if lifecycle == LC_RECYCLED:
                return {"ok": False, "code": "MODEL_RECYCLED", "message": f"{version_no} 已回收卸下，不能再发起转正"}

            pending = next((n for n in notes
                            if _s(n.get("转正版本")) == version_no and n.get("状态") == "待审批"), None)
            if pending is not None:
                return {
                    "ok": True, "deduped": True,
                    "message": f"{version_no} 的推理生效交割单 {pending['交割单号']} 已出具，正在等待审批人确认",
                    "note": self.note_view(pending, orders),
                    "交割单号": pending["交割单号"],
                }
            done = next((n for n in notes
                         if _s(n.get("转正版本")) == version_no and n.get("状态") in ("已生效", "切换完成")), None)
            if done is not None and lifecycle in (LC_PROMOTED, LC_SWITCHED):
                return {
                    "ok": True, "deduped": True,
                    "message": f"{version_no} 已完成转正，交割单 {done['交割单号']} 已生效",
                    "note": self.note_view(done, orders),
                    "交割单号": done["交割单号"],
                }

            old = next((m for m in models
                         if m is not version and _s(m.get("版本角色")) == ROLE_EFFECTIVE), None)
            if old is None:
                old = next((m for m in models
                             if m is not version
                             and normalize_lifecycle(m.get("流转状态")) in (LC_PROMOTED, LC_SWITCHED)), None)
            note_no = _biz_no("HD", notes, "交割单号")
            ts = now_ts()
            note = {
                "id": _next_id(notes),
                "交割单号": note_no,
                "note_no": note_no,
                "标题": f"推理生效交割单 · {version_no} 试放转正",
                "原版本": _s(old.get("版本号")) if old else "",
                "原版本标识": _s(old.get("模型标识") or old.get("登记编号")) if old else "",
                "原工件标识": _s(old.get("工件标识")) if old else "",
                "转正版本": version_no,
                "转正版本标识": _s(version.get("模型标识") or version.get("登记编号")),
                "转正工件标识": _s(version.get("工件标识")),
                "发布负责人": operator,
                "发起时间": ts,
                "审批人": "",
                "审批时间": "",
                "生效时间": "",
                "切换完成时间": "",
                "状态": "待审批",
                "阶段": "pending_approval",
                "备注": remark or "试放指标达标，向预测入口交割正式版本",
                "回收单": None,
                "时间线": [],
            }
            _timeline(note, "发起试放转正",
                      f"发布负责人选择 {version_no} 转正并出具交割单 {note_no}；"
                      f"在途旧版为 {note['原版本'] or '无'}，待审批人在两次预测之间确认",
                      operator)
            notes.append(note)

            version["流转状态"] = LC_PROMOTING
            version["版本角色"] = ROLE_TRIAL
            version["转正交割单"] = note_no
            if old is not None:
                old["版本角色"] = ROLE_OLD
            self._event(snap, "试放转正",
                        f"{operator} 对 {version_no} 发起试放转正，出具推理生效交割单 {note_no}；"
                        f"原生效版本 {note['原版本'] or '无'} 转为旧版",
                        operator, note_no)
            view = self.note_view(note, orders)
            return {
                "ok": True,
                "message": f"已取得推理生效交割单 {note_no}：{version_no} 待审批人确认；"
                           f"当前在途 {view['在途数量']} 笔、新接 {view['新接数量']} 笔已按实际模型区分",
                "note": view,
                "交割单号": note_no,
            }

    def approve_note(self, ref: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        operator = _s(_pick(payload, "审批人", "approver", "operator", "actor")) or "审批人"
        with store.write_all(ALL_COLLECTIONS) as snap:
            notes = snap[NOTE_COLLECTION]
            models = snap[MODEL_COLLECTION]
            orders = snap[ORDER_COLLECTION]
            note = _find_by_ref(notes, ref, ("交割单号", "note_no"))
            if note is None:
                return {"ok": False, "code": "NOTE_NOT_FOUND", "message": f"交割单 {ref} 不存在"}
            if note.get("状态") == "已生效":
                return {"ok": True, "deduped": True,
                        "message": f"交割单 {note['交割单号']} 已由 {note.get('审批人')} 确认生效",
                        "note": self.note_view(note, orders)}
            if note.get("状态") == "切换完成":
                return {"ok": True, "deduped": True,
                        "message": f"交割单 {note['交割单号']} 已切换完成",
                        "note": self.note_view(note, orders)}
            if note.get("状态") != "待审批":
                return {"ok": False, "code": "NOTE_STATE", "message": f"交割单当前状态为「{note.get('状态')}」，不能审批"}

            ts = now_ts()
            note["状态"] = "已生效"
            note["阶段"] = "effective"
            note["审批人"] = operator
            note["审批时间"] = ts
            note["生效时间"] = ts
            _timeline(note, "审批确认转正",
                      f"审批人 {operator} 确认 {note['转正版本']} 转正，交割单生效；"
                      f"预测入口此后新接请求使用 {note['转正版本']}，在途 {note['原版本']} 申请仍按原签收归因",
                      operator)
            new_version = _find_by_ref(models, note["转正版本"], ("版本号", "模型标识", "登记编号"))
            if new_version is not None:
                new_version["流转状态"] = LC_PROMOTED
                new_version["版本角色"] = ROLE_EFFECTIVE
                new_version["转正时间"] = ts
            old_version = _find_by_ref(models, note.get("原版本"), ("版本号", "模型标识", "登记编号")) if note.get("原版本") else None
            if old_version is not None:
                old_version["版本角色"] = ROLE_OLD
            self._event(snap, "确认转正",
                        f"{operator} 审批确认交割单 {note['交割单号']}：{note['转正版本']} 成为预测入口生效模型",
                        operator, note["交割单号"])
            view = self.note_view(note, orders)
            return {
                "ok": True,
                "message": f"审批已确认：{note['转正版本']} 转正生效，新接预测使用该版本；"
                           f"交割单 {note['交割单号']} 关联在途 {view['在途数量']} 笔、新接 {view['新接数量']} 笔",
                "note": view,
                "交割单号": note["交割单号"],
            }

    # ------------------------------------------------------------------
    # 旧版回收 / 切换完成
    # ------------------------------------------------------------------
    def recycle_version(self, ref: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        operator = _s(_pick(payload, "请求人", "操作人", "operator", "发布负责人")) or "发布端"
        reason = _s(_pick(payload, "回收原因", "原因", "reason", "备注")) or "新版已确认生效，发布端准备卸下旧版"
        with store.write_all(ALL_COLLECTIONS) as snap:
            models = snap[MODEL_COLLECTION]
            orders = snap[ORDER_COLLECTION]
            recycles = snap[RECYCLE_COLLECTION]
            notes = snap[NOTE_COLLECTION]
            version = _find_by_ref(models, ref, ("版本号", "模型标识", "登记编号", "工件标识"))
            if version is None:
                return {"ok": False, "code": "MODEL_NOT_FOUND", "message": f"模型版本 {ref} 不存在"}
            version_no = _s(version.get("版本号"))
            if normalize_lifecycle(version.get("流转状态")) == LC_RECYCLED:
                return {"ok": False, "code": "ALREADY_RECYCLED", "message": f"{version_no} 已回收卸下"}

            version["流转状态"] = LC_RECYCLING
            version["版本角色"] = ROLE_OLD
            rcy_no = _biz_no("RCY", recycles, "回收单号")
            affected: list[dict[str, Any]] = []
            pending_nos: list[str] = []
            for order in orders:
                if _s(order.get("模型版本")) != version_no:
                    continue
                unresolved = not order.get("结果") or order.get("阶段") in ("accepted", "waiting", "dispatched", "conflict")
                reason_text = self._pending_reason(order, version_no)
                order["待处理原因"] = reason_text
                summary = self.order_summary(order)
                if unresolved:
                    affected.append(summary)
                    pending_nos.append(_s(order.get("申请编号")))
            recycle = {
                "id": _next_id(recycles),
                "回收单号": rcy_no,
                "recycle_no": rcy_no,
                "版本": version_no,
                "模型标识": _s(version.get("模型标识") or version.get("登记编号")),
                "工件标识": _s(version.get("工件标识")),
                "回收原因": reason,
                "请求人": operator,
                "请求时间": now_ts(),
                "状态": "回收中",
                "影响申请": [item["申请编号"] for item in affected],
                "待处理申请": pending_nos,
            }
            recycles.append(recycle)
            version["回收单号"] = rcy_no
            note = next((n for n in notes
                         if _s(n.get("原版本")) == version_no and n.get("状态") == "已生效"), None)
            if note is not None:
                note["回收单"] = {"回收单号": rcy_no, "状态": "回收中", "原因": reason, "请求时间": recycle["请求时间"]}
                _timeline(note, "请求回收旧版", f"{operator} 请求回收 {version_no}（回收单 {rcy_no}）；待处理在途申请：{ '、'.join(pending_nos) or '无' }", operator)
            self._event(snap, "请求回收",
                        f"{operator} 请求回收 {version_no}（{rcy_no}），{len(affected)} 笔在途申请待回执/恢复",
                        operator, rcy_no)
            return {
                "ok": True,
                "message": f"已请求回收 {version_no}（回收单 {rcy_no}）；旧申请可查待处理原因，"
                           f"共 {len(affected)} 笔在途申请尚未闭环，不会被新预测替代",
                "recycle": recycle,
                "affected_orders": affected,
                "version": version,
            }

    def complete_recycle(self, ref: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        operator = _s(_pick(payload, "操作人", "operator", "发布负责人")) or "发布端"
        with store.write_all(ALL_COLLECTIONS) as snap:
            recycles = snap[RECYCLE_COLLECTION]
            models = snap[MODEL_COLLECTION]
            orders = snap[ORDER_COLLECTION]
            notes = snap[NOTE_COLLECTION]
            recycle = _find_by_ref(recycles, ref, ("回收单号", "recycle_no"))
            if recycle is None:
                version = _find_by_ref(models, ref, ("版本号", "模型标识", "登记编号", "回收单号"))
                if version is not None and version.get("回收单号"):
                    recycle = _find_by_ref(recycles, version["回收单号"], ("回收单号",))
            if recycle is None:
                return {"ok": False, "code": "RECYCLE_NOT_FOUND", "message": f"回收单 {ref} 不存在"}
            version_no = _s(recycle.get("版本"))
            unresolved = [
                self.order_summary(o) for o in orders
                if _s(o.get("模型版本")) == version_no
                and (not o.get("结果") or o.get("阶段") in ("accepted", "waiting", "dispatched", "conflict"))
            ]
            if unresolved:
                return {
                    "ok": False, "code": "RECYCLE_BLOCKED",
                    "message": f"{version_no} 仍有 {len(unresolved)} 笔在途申请未取得可核对结果，不能完成卸下："
                               + "、".join(item["申请编号"] for item in unresolved),
                    "unresolved": unresolved,
                }
            ts = now_ts()
            recycle["状态"] = "已完成"
            recycle["完成时间"] = ts
            version = _find_by_ref(models, version_no, ("版本号", "模型标识", "登记编号"))
            if version is not None:
                version["流转状态"] = LC_RECYCLED
                version["版本角色"] = ROLE_RETIRED
                version["卸下时间"] = ts
            note = next((n for n in notes
                         if _s(n.get("原版本")) == version_no and n.get("状态") == "已生效"), None)
            if note is not None:
                note["状态"] = "切换完成"
                note["阶段"] = "switch_completed"
                note["切换完成时间"] = ts
                note["回收单"] = {"回收单号": recycle["回收单号"], "状态": "已完成", "完成时间": ts}
                _timeline(note, "切换完成", f"旧版 {version_no} 已回收卸下，全部在途归因闭环，{note['转正版本']} 切换完成", operator)
                new_version = _find_by_ref(models, note.get("转正版本"), ("版本号", "模型标识", "登记编号"))
                if new_version is not None:
                    new_version["流转状态"] = LC_SWITCHED
                    new_version["版本角色"] = ROLE_EFFECTIVE
            self._event(snap, "切换完成", f"回收单 {recycle['回收单号']} 完成：{version_no} 已卸下，转正链路切换完成", operator, recycle["回收单号"])
            return {
                "ok": True,
                "message": f"{version_no} 已回收卸下，转正交割单 {note['交割单号'] if note else ''} 状态=切换完成".strip(),
                "recycle": recycle,
                "note": self.note_view(note, orders) if note else None,
            }

    @staticmethod
    def _pending_reason(order: dict[str, Any], version_no: str) -> str:
        signoff = order.get("签收") or {}
        no = _s(order.get("申请编号"))
        if order.get("冲突"):
            return f"申请 {no} 的 {version_no} 签收件收到身份不符的来件并已隔离，需值班人恢复旧工件后再等原回执"
        if signoff:
            return (f"旧版 {version_no} 执行器已签收（签收号 {signoff.get('签收号')}，"
                    f"工件 {signoff.get('工件标识')}）但未返回收件/结果确认；申请 {no} 处于等待回执，"
                    f"断线恢复的迟到回执须按原签收归因到本单")
        return (f"申请 {no} 已受理并锁定 {version_no} 身份，旧执行器已领取但签收回单与收件确认尚未交回；"
                f"需先交回签收再核对回执，不能被同正文的新预测替代")

    # ------------------------------------------------------------------
    # 预测申请：受理 / 签收 / 交回签收 / 收件确认 / 回执 / 重试 / 补领
    # ------------------------------------------------------------------
    def accept_order(self, payload: dict[str, Any]) -> dict[str, Any]:
        request_id = _s(_pick(payload, "请求标识", "request_id", "申请编号", "order_no"))
        case_id = _s(_pick(payload, "案例编号", "case_id"))
        case_text = _s(_pick(payload, "案例正文", "正文", "case_text", "description", "内容"))
        if not case_text and not case_id:
            return {"ok": False, "code": "MISSING_CASE", "message": "受理预测需要案例编号或案例正文"}
        operator = _s(_pick(payload, "受理人", "operator", "值班人")) or "值班员"
        with store.write_all(ALL_COLLECTIONS) as snap:
            orders = snap[ORDER_COLLECTION]
            models = snap[MODEL_COLLECTION]
            if request_id:
                existing = _find_by_ref(orders, request_id, ("申请编号", "请求标识", "order_no"))
                if existing is not None:
                    return {"ok": True, "deduped": True,
                            "message": f"申请 {existing['申请编号']} 已受理，按原单返回，不重复建单",
                            "order": existing}
            model_ref = _s(_pick(payload, "模型版本", "model_version", "version"))
            if model_ref:
                model = _find_by_ref(models, model_ref, ("版本号", "模型标识", "登记编号", "工件标识"))
                if model is None:
                    return {"ok": False, "code": "MODEL_NOT_FOUND", "message": f"指定的模型版本 {model_ref} 不存在"}
            else:
                model = next((m for m in models if _s(m.get("版本角色")) == ROLE_EFFECTIVE), None)
                if model is None:
                    model = next((m for m in models
                                  if normalize_lifecycle(m.get("流转状态")) in (LC_PROMOTED, LC_SWITCHED)), None)
                if model is None:
                    return {"ok": False, "code": "NO_EFFECTIVE_MODEL",
                            "message": "预测入口尚无已确认生效的模型版本，无法受理申请"}
            order_no = _s(_pick(payload, "申请编号", "order_no")) or _biz_no("REQ", orders, "申请编号")
            ts = now_ts()
            order = {
                "id": _next_id(orders),
                "申请编号": order_no,
                "请求标识": request_id or order_no,
                "案例编号": case_id or f"CASE-{order_no}",
                "案例正文": case_text,
                "收集渠道": _s(_pick(payload, "收集渠道", "channel")) or "工作台",
                "受理人": operator,
                "受理时间": ts,
                "模型版本": _s(model.get("版本号")),
                "模型标识": _s(model.get("模型标识") or model.get("登记编号")),
                "工件标识": _s(model.get("工件标识")),
                "默认执行器": _s(model.get("默认执行器")),
                "受理时模型状态": normalize_lifecycle(model.get("流转状态")),
                "阶段": "accepted",
                "流转状态": PHASE_LABELS["accepted"],
                "status": PHASE_LABELS["accepted"],
                "签收状态": "未签收",
                "待处理原因": "",
                "签收": None,
                "收件确认": {"已确认": False, "回执号": "", "时间": ""},
                "结果": None,
                "冲突": None,
                "执行记录": [],
                "重试记录": [],
                "补领核对": None,
                "恢复记录": None,
                "复核编号": [],
                "时间线": [],
            }
            _timeline(order, "受理预测申请",
                      f"预测入口受理并冻结当时路由模型 {order['模型版本']}"
                      f"（{order['模型标识']} / 工件 {order['工件标识']}），此后转正切换不改写本单身份",
                      operator)
            orders.append(order)
            self._event(snap, "受理预测",
                        f"{operator} 受理申请 {order_no}（案例 {order['案例编号']}），使用模型 {order['模型版本']}",
                        operator, order_no)
            return {"ok": True, "message": f"预测申请 {order_no} 已受理，锁定模型 {order['模型版本']}（{order['模型标识']}）",
                    "order": order}

    def _apply_signoff(self, order: dict[str, Any], payload: dict[str, Any], *, recovered: bool) -> dict[str, Any]:
        """把签收落到申请单；同一签收号幂等，不同签收号不允许产生第二次有效执行。"""
        ts = now_ts()
        incoming_no = _s(_pick(payload, "签收号", "signoff_no"))
        executor = _s(_pick(payload, "执行器", "executor", "签收人")) or order.get("默认执行器") or f"executor-{order.get('模型版本')}"
        signed_at = _s(_pick(payload, "签收时间", "signed_at", "领取时间")) or ts
        sign_version = _s(_pick(payload, "模型版本", "sign_model", "version")) or _s(order.get("模型版本"))
        sign_code = _s(_pick(payload, "模型标识", "sign_model_code")) or _s(order.get("模型标识"))
        sign_artifact = _s(_pick(payload, "工件标识", "artifact_id")) or _s(order.get("工件标识"))

        existing = order.get("签收")
        if existing is not None:
            if incoming_no and incoming_no != _s(existing.get("签收号")):
                # 只记录异常来件并拒绝第二次签收；原签收仍然有效，主状态不被改写，
                # 避免一笔被拒的重复签收把等待回执的单子误判成冲突。
                anomaly = {
                    "时间": ts,
                    "原因": f"收到与原签收 {existing.get('签收号')} 不同的签收号 {incoming_no}，"
                            f"按「只允许一次有效执行」拒绝第二次签收",
                    "code": "DUPLICATE_SIGNOFF",
                    "来件签收号": incoming_no,
                }
                order.setdefault("签收异常", []).append(anomaly)
                _timeline(order, "重复签收已拒绝", anomaly["原因"], _s(_pick(payload, "操作人", "operator")))
                return {"ok": False, "code": "DUPLICATE_SIGNOFF",
                        "message": anomaly["原因"], "order": order,
                        "existing_signoff": existing}
            existing["交回时间"] = ts if recovered else _s(existing.get("交回时间"))
            if signed_at:
                existing["签收时间"] = signed_at
            _timeline(order, "交回签收（断线恢复）" if recovered else "签收核对",
                      f"签收单 {existing.get('签收号')} 与原记录核对一致（{existing.get('模型版本')} / {existing.get('工件标识')}），"
                      f"复用唯一有效执行，不重复派发",
                      _s(_pick(payload, "操作人", "operator")))
            return {"ok": True, "deduped": True,
                    "message": f"签收 {existing.get('签收号')} 已核对一致，原申请只有一次有效执行",
                    "order": order, "signoff": existing}

        signoff = {
            "签收号": incoming_no or f"SIG-{order['申请编号']}",
            "执行器": executor,
            "模型版本": sign_version,
            "模型标识": sign_code,
            "工件标识": sign_artifact,
            "签收时间": signed_at,
            "交回时间": ts if recovered else "",
            "来源": "恢复交回" if recovered else "工作台领取",
        }
        order["签收"] = signoff
        order["签收状态"] = "已签收"
        order["执行记录"].append({
            "执行号": f"EXEC-{order['申请编号']}",
            "签收号": signoff["签收号"],
            "模型版本": signoff["模型版本"],
            "模型标识": signoff["模型标识"],
            "工件标识": signoff["工件标识"],
            "执行器": executor,
            "状态": "已签收",
            "时间": signed_at,
            "有效": True,
        })
        if not order.get("结果"):
            self._set_phase(order, "waiting")
        _timeline(order, "执行器签收",
                  f"执行器 {executor} 领取并签收 {signoff['签收号']}，"
                  f"签收模型身份 {sign_version} / {sign_artifact}；此后等待收件与结果回执",
                  executor)
        return {"ok": True, "message": f"申请 {order['申请编号']} 已签收（{signoff['签收号']}，模型 {sign_version}）",
                "order": order, "signoff": signoff}

    def claim_order(self, ref: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        with store.write_all(ALL_COLLECTIONS) as snap:
            order = _find_by_ref(snap[ORDER_COLLECTION], ref, ("申请编号", "请求标识", "order_no"))
            if order is None:
                return {"ok": False, "code": "ORDER_NOT_FOUND", "message": f"预测申请 {ref} 不存在"}
            result = self._apply_signoff(order, payload, recovered=False)
            self._event(snap, "执行签收", result["message"], _s(order.get("签收", {}).get("执行器")), _s(order.get("申请编号")))
            return result

    def return_signoff(self, ref: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """断线恢复时交回旧执行器的原始签收单。"""
        payload = payload or {}
        with store.write_all(ALL_COLLECTIONS) as snap:
            order = _find_by_ref(snap[ORDER_COLLECTION], ref, ("申请编号", "请求标识", "order_no"))
            if order is None:
                return {"ok": False, "code": "ORDER_NOT_FOUND", "message": f"预测申请 {ref} 不存在"}
            result = self._apply_signoff(order, payload, recovered=True)
            self._event(snap, "交回签收", result["message"],
                        _s(_pick(payload, "操作人", "operator")), _s(order.get("申请编号")))
            return result

    def confirm_receipt(self, ref: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        operator = _s(_pick(payload, "操作人", "operator", "执行器")) or "旧执行器"
        with store.write_all(ALL_COLLECTIONS) as snap:
            order = _find_by_ref(snap[ORDER_COLLECTION], ref, ("申请编号", "请求标识", "order_no"))
            if order is None:
                return {"ok": False, "code": "ORDER_NOT_FOUND", "message": f"预测申请 {ref} 不存在"}
            ts = now_ts()
            order["收件确认"] = {
                "已确认": True,
                "回执号": _s(_pick(payload, "回执号", "receipt_no")) or f"RCPT-{order['申请编号']}",
                "时间": ts,
            }
            if order.get("阶段") == "accepted":
                self._set_phase(order, "waiting")
            _timeline(order, "收件确认", f"执行器确认收到案例材料（{order['收件确认']['回执号']}），继续等待结果", operator)
            self._event(snap, "收件确认", f"申请 {order['申请编号']} 收到收件确认", operator, _s(order.get("申请编号")))
            return {"ok": True, "message": f"申请 {order['申请编号']} 收件已确认", "order": order}

    def submit_result(self, ref: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """结果回执（含迟到回执）：按路径上的申请单归因，并核对签收模型身份。"""
        payload = payload or {}
        with store.write_all(ALL_COLLECTIONS) as snap:
            order = _find_by_ref(snap[ORDER_COLLECTION], ref, ("申请编号", "请求标识", "order_no"))
            if order is None:
                return {"ok": False, "code": "ORDER_NOT_FOUND", "message": f"预测申请 {ref} 不存在"}
            result = self._attach_result(order, payload, snap)
            if result.get("ok"):
                self._event(snap, "结果回执", result["message"],
                            _s(_pick(payload, "来源", "source", "操作人")) or "执行器",
                            _s(order.get("申请编号")))
            return result

    def callback_ingress(self, payload: dict[str, Any]) -> dict[str, Any]:
        """通用回执入口：可用申请号/签收号/案例编号/正文定位原请求。

        同正文存在多笔申请时拒绝猜测，返回候选单，避免 v2 结果覆盖 v1 已领件。
        """
        with store.write_all(ALL_COLLECTIONS) as snap:
            orders = snap[ORDER_COLLECTION]
            ref = _s(_pick(payload, "申请编号", "请求标识", "request_id", "order_no", "预测编号"))
            order = _find_by_ref(orders, ref, ("申请编号", "请求标识", "order_no", "预测编号")) if ref else None
            if order is None:
                signoff_no = _s(_pick(payload, "签收号", "signoff_no"))
                if signoff_no:
                    order = next((o for o in orders if _s((o.get("签收") or {}).get("签收号")) == signoff_no), None)
            if order is None:
                case_id = _s(_pick(payload, "案例编号", "case_id"))
                if case_id:
                    matches = [o for o in orders if _s(o.get("案例编号")) == case_id]
                    order = matches[0] if len(matches) == 1 else None
                    candidates = matches
                else:
                    candidates = []
                if order is None:
                    text = _s(_pick(payload, "案例正文", "正文", "case_text"))
                    if text:
                        candidates = [o for o in orders if _s(o.get("案例正文")) == text]
                        if len(candidates) == 1:
                            order = candidates[0]
                if order is None:
                    if candidates:
                        return {"ok": False, "code": "AMBIGUOUS_TARGET",
                                "message": "同一正文/编号对应多笔预测申请，回执必须带申请编号或签收号，不能按正文猜测归因",
                                "candidates": [self.order_summary(o) for o in candidates]}
                    return {"ok": False, "code": "TARGET_NOT_FOUND",
                            "message": "回执无法定位到任何已受理预测申请，请携带申请编号或签收号"}
            result = self._attach_result(order, payload, snap)
            if result.get("ok"):
                self._event(snap, "结果回执(入口)", result["message"],
                            _s(_pick(payload, "来源", "source")) or "回执入口",
                            _s(order.get("申请编号")))
            return result

    def _attach_result(self, order: dict[str, Any], payload: dict[str, Any], snap: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
        signoff = order.get("签收") or {}
        expected_version = _s(signoff.get("模型版本") or order.get("模型版本"))
        expected_code = _s(signoff.get("模型标识") or order.get("模型标识"))
        expected_artifact = _s(signoff.get("工件标识") or order.get("工件标识"))

        incoming_signoff = _s(_pick(payload, "签收号", "signoff_no"))
        if signoff and incoming_signoff and incoming_signoff != _s(signoff.get("签收号")):
            return self._quarantine(order, f"回执签收号 {incoming_signoff} 与原签收 {signoff.get('签收号')} 不一致",
                                    "SIGNOFF_MISMATCH", payload)
        incoming_version = _s(_pick(payload, "模型版本", "model_version", "version"))
        if incoming_version and expected_version and incoming_version != expected_version:
            return self._quarantine(
                order,
                f"回执模型身份为 {incoming_version}，但本单原签收/受理身份是 {expected_version}（工件 {expected_artifact}）；"
                f"迟到结果仍须落回原请求，不能用新模型覆盖已领件",
                "MODEL_IDENTITY_MISMATCH", payload, expected=(expected_version, expected_artifact),
            )
        incoming_artifact = _s(_pick(payload, "工件标识", "artifact_id", "artifact"))
        if incoming_artifact and expected_artifact and incoming_artifact != expected_artifact:
            return self._quarantine(order, f"回执工件 {incoming_artifact} 与原签收工件 {expected_artifact} 不一致",
                                    "ARTIFACT_MISMATCH", payload, expected=(expected_version, expected_artifact))

        category = _s(_pick(payload, "预测类别", "实际类目", "category", "最终类别"))
        if not category:
            return {"ok": False, "code": "MISSING_CATEGORY", "message": "结果回执缺少预测类别（实际类目）"}

        existing = order.get("结果")
        result_no = _s(_pick(payload, "结果号", "result_no")) or f"RES-{order['申请编号']}"
        if existing is not None:
            same_no = result_no and result_no == _s(existing.get("结果号"))
            same_content = category == _s(existing.get("预测类别")) and incoming_version == _s(existing.get("模型版本"))
            if same_no or same_content:
                return {"ok": True, "deduped": True,
                        "message": f"回执 {existing.get('结果号')} 已登记，重复迟到回执按原单幂等处理",
                        "order": order, "result": existing}
            return {"ok": False, "code": "RESULT_CONFLICT",
                    "message": f"原申请 {order['申请编号']} 已有 {existing.get('模型版本')} 结果「{existing.get('预测类别')}」，"
                               f"归因固定，新回执不能替换",
                    "order": order, "existing_result": existing}

        ts = now_ts()
        result = {
            "结果号": result_no,
            "预测类别": category,
            "置信度": _s(_pick(payload, "置信度", "confidence")),
            # 归因身份一律以原签收/受理快照为准，防止来件串号改写版本
            "模型版本": expected_version,
            "模型标识": expected_code,
            "工件标识": expected_artifact,
            "回执时间": ts,
            "来源": _s(_pick(payload, "来源", "source")) or "结果回执",
            "回执签收号": _s(signoff.get("签收号")) or incoming_signoff,
        }
        order["结果"] = result
        order["冲突"] = None
        self._set_phase(order, "has_result")
        order["待处理原因"] = ""
        for execution in order.get("执行记录", []):
            if execution.get("有效", True) and execution.get("状态") == "已签收":
                execution["状态"] = "已回执"
                execution["结果号"] = result_no
                execution["回执时间"] = ts
        _timeline(order, "结果回执到达",
                  f"收到 {expected_version} 迟到/正式回执：实际类目「{category}」"
                  f"（置信度 {result['置信度'] or '—'}，结果号 {result_no}），归因锁定本申请",
                  result["来源"])
        self._project_prediction(snap[PREDICTION_COLLECTION], order, result)
        return {"ok": True, "message": f"结果已落回原申请 {order['申请编号']}：{expected_version} / 「{category}」",
                "order": order, "result": result}

    @staticmethod
    def _project_prediction(predictions: list[dict[str, Any]], order: dict[str, Any], result: dict[str, Any]) -> None:
        """把已受理结果投影到通用 prediction 模块，供预测结果工作台与旧复核链路读取。"""
        row = next((p for p in predictions if _s(p.get("登记编号")) == _s(order.get("申请编号"))
                    or _s(p.get("申请编号")) == _s(order.get("申请编号"))), None)
        if row is None:
            row = {"id": _next_id(predictions)}
            predictions.append(row)
        row.update({
            "status": "待确认",
            "pending": True,
            "abnormal": False,
            "案例编号": order.get("案例编号", ""),
            "预测类别": result.get("预测类别", ""),
            "置信度": result.get("置信度", ""),
            "模型版本": result.get("模型版本", ""),
            "登记编号": order.get("申请编号", ""),
            "申请编号": order.get("申请编号", ""),
            "签收号": result.get("回执签收号", ""),
            "模型标识": result.get("模型标识", ""),
            "工件标识": result.get("工件标识", ""),
            "案例正文": order.get("案例正文", ""),
            "负责人": order.get("受理人", ""),
            "附注": f"转正交割流程结果；{result.get('结果号')}",
        })

    def _quarantine(self, order: dict[str, Any], reason: str, code: str,
                    payload: dict[str, Any], expected: tuple[str, str] | None = None) -> dict[str, Any]:
        order["冲突"] = {
            "时间": now_ts(), "原因": reason, "code": code,
            "来件": {k: payload.get(k) for k in ("模型版本", "model_version", "工件标识", "artifact_id", "签收号", "预测类别", "category")
                     if k in payload},
            "期望身份": list(expected) if expected else None,
        }
        self._set_phase(order, "conflict")
        _timeline(order, "身份冲突已隔离", reason, _s(_pick(payload, "操作人", "operator")))
        return {"ok": False, "code": code, "message": reason, "order": order,
                "expected": expected and {"模型版本": expected[0], "工件标识": expected[1]}}

    def retry_order(self, ref: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """从工作台重试原申请：幂等复用唯一有效执行，绝不第二次执行。"""
        payload = payload or {}
        operator = _s(_pick(payload, "操作人", "operator", "值班人")) or "值班员"
        idem_key = _s(_pick(payload, "幂等键", "idempotency_key", "retry_key"))
        with store.write_all(ALL_COLLECTIONS) as snap:
            order = _find_by_ref(snap[ORDER_COLLECTION], ref, ("申请编号", "请求标识", "order_no"))
            if order is None:
                return {"ok": False, "code": "ORDER_NOT_FOUND", "message": f"预测申请 {ref} 不存在"}
            if idem_key and any(_s(r.get("幂等键")) == idem_key for r in order.get("重试记录", [])):
                return {"ok": True, "deduped": True,
                        "message": "相同重试请求已处理过，按原签收返回当前状态", "order": order}
            ts = now_ts()
            valid_executions = [e for e in order.get("执行记录", []) if e.get("有效", True)]
            current = self.order_summary(order)
            record = {
                "时间": ts, "操作人": operator, "幂等键": idem_key,
                "当时状态": order.get("流转状态"), "去重": bool(valid_executions or order.get("签收") or order.get("结果")),
            }
            order.setdefault("重试记录", []).append(record)
            if order.get("结果"):
                _timeline(order, "重试原申请", f"{operator} 重试：原申请已有结果，按原签收核对为「{order['流转状态']}」，未产生新执行", operator)
                self._event(snap, "重试原申请", f"申请 {order['申请编号']} 重试命中已有结果，幂等返回", operator, _s(order["申请编号"]))
                return {"ok": True, "deduped": True, "execution_count": len(valid_executions),
                        "state": order.get("流转状态"), "phase": order.get("阶段"),
                        "message": f"原申请已有 {order['结果']['模型版本']} 结果「{order['结果']['预测类别']}」；重试只核对原签收，有效执行仍为 1 次",
                        "order": order, "check": current}
            if valid_executions or order.get("签收"):
                _timeline(order, "重试原申请",
                          f"{operator} 重试：原签收 {(_s((order.get('签收') or {}).get('签收号')))} 仍有效，"
                          f"复用唯一执行，当前状态「{order.get('流转状态')}」", operator)
                self._event(snap, "重试原申请", f"申请 {order['申请编号']} 重试复用原签收，未重复执行", operator, _s(order["申请编号"]))
                return {"ok": True, "deduped": True, "execution_count": max(1, len(valid_executions)),
                        "state": order.get("流转状态"), "phase": order.get("阶段"),
                        "message": f"重试未发起第二次执行：原申请已有唯一有效签收（{order['签收'].get('签收号')}，"
                                   f"{order['签收'].get('模型版本')}），当前为「{order.get('流转状态')}」，可按原签收核对",
                        "order": order, "check": current}
            # 尚无任何有效执行：按受理时冻结的模型身份补发唯一一次执行（不跟随当前新版本）
            execution = {
                "执行号": f"EXEC-{order['申请编号']}",
                "签收号": "",
                "模型版本": order.get("模型版本"),
                "模型标识": order.get("模型标识"),
                "工件标识": order.get("工件标识"),
                "执行器": order.get("默认执行器"),
                "状态": "已派发",
                "时间": ts,
                "有效": True,
            }
            order["执行记录"].append(execution)
            record["去重"] = False
            self._set_phase(order, "dispatched")
            _timeline(order, "重试补发", f"{operator} 重试：原申请无签收记录，按受理时锁定的 {order['模型版本']} 补发唯一执行", operator)
            self._event(snap, "重试原申请", f"申请 {order['申请编号']} 首次补发执行（锁定 {order['模型版本']}）", operator, _s(order["申请编号"]))
            return {"ok": True, "deduped": False, "execution_count": 1,
                    "state": order.get("流转状态"), "phase": order.get("阶段"),
                    "message": f"原申请此前无有效签收，已按当时模型 {order['模型版本']} 补发唯一执行",
                    "order": order, "check": current}

    def reclaim_check(self, ref: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """值班人补领原预测：核对当时模型与实际收件，给出三态结论。"""
        payload = payload or {}
        operator = _s(_pick(payload, "值班人", "操作人", "operator")) or "值班员"
        with store.write_all(ALL_COLLECTIONS) as snap:
            order = _find_by_ref(snap[ORDER_COLLECTION], ref, ("申请编号", "请求标识", "order_no"))
            if order is None:
                return {"ok": False, "code": "ORDER_NOT_FOUND", "message": f"预测申请 {ref} 不存在"}
            decision, checks = self._reclaim_decision(order)
            record = {"时间": now_ts(), "值班人": operator, "结论": decision, "核对项": checks}
            order["补领核对"] = record
            _timeline(order, "值班补领核对", f"{operator} 补领核对结论：{decision}（受理 {checks['受理模型']} / 签收 {checks['签收模型']} / 回执 {checks['回执模型']}）", operator)
            self._event(snap, "补领核对", f"申请 {order['申请编号']} 补领核对结论={decision}", operator, _s(order.get("申请编号")))
            message = {
                DECISION_CONTINUE: f"核对一致：原预测由 {checks['签收模型'] or checks['受理模型']} 签收并实际回执「{checks['回执类目']}」，可继续人工复核",
                DECISION_WAIT: f"已核对原签收（{checks['签收号']}，模型 {checks['签收模型']} / 工件 {checks['签收工件']}），但实际回执未到，状态为等回执",
                DECISION_RESTORE: "核对发现模型身份/工件不一致、签收冲突或原工件缺失，状态为恢复旧工件；请执行恢复后再等原回执",
            }[decision]
            return {"ok": True, "decision": decision, "decision_code": {
                DECISION_CONTINUE: "continue", DECISION_WAIT: "await_receipt", DECISION_RESTORE: "restore_artifact"}[decision],
                    "message": message, "checks": checks, "order": order}

    @staticmethod
    def _reclaim_decision(order: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        signoff = order.get("签收") or {}
        result = order.get("结果") or {}
        checks = {
            "申请编号": order.get("申请编号"),
            "案例编号": order.get("案例编号"),
            "受理模型": order.get("模型版本"),
            "受理工件": order.get("工件标识"),
            "签收号": signoff.get("签收号", ""),
            "签收模型": signoff.get("模型版本", ""),
            "签收工件": signoff.get("工件标识", ""),
            "回执模型": result.get("模型版本", ""),
            "回执工件": result.get("工件标识", ""),
            "回执类目": result.get("预测类别", ""),
            "签收与受理一致": bool(signoff) and _s(signoff.get("模型版本")) == _s(order.get("模型版本")),
            "回执与签收一致": bool(result and signoff)
                             and _s(result.get("模型版本")) == _s(signoff.get("模型版本"))
                             and _s(result.get("工件标识")) == _s(signoff.get("工件标识")),
            "有实际收件": bool(result),
            "有效执行次数": len([e for e in order.get("执行记录", []) if e.get("有效", True)]),
            "隔离冲突": bool(order.get("冲突")),
        }
        if order.get("冲突") or order.get("工件错位"):
            return DECISION_RESTORE, checks
        if result and (checks["回执与签收一致"] or (
                not signoff and _s(result.get("模型版本")) == _s(order.get("模型版本")))):
            return DECISION_CONTINUE, checks
        if signoff:
            return DECISION_WAIT, checks
        return DECISION_RESTORE, checks

    def restore_artifact(self, ref: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        """按原签收/受理快照恢复旧工件与原申请归因，拒绝新模型覆盖。"""
        payload = payload or {}
        operator = _s(_pick(payload, "操作人", "值班人", "operator")) or "值班员"
        with store.write_all(ALL_COLLECTIONS) as snap:
            order = _find_by_ref(snap[ORDER_COLLECTION], ref, ("申请编号", "请求标识", "order_no"))
            if order is None:
                return {"ok": False, "code": "ORDER_NOT_FOUND", "message": f"预测申请 {ref} 不存在"}
            ts = now_ts()
            if not order.get("签收"):
                signoff = {
                    "签收号": _s(_pick(payload, "签收号", "signoff_no")) or f"SIG-{order['申请编号']}",
                    "执行器": _s(_pick(payload, "执行器", "executor")) or order.get("默认执行器") or f"executor-{order.get('模型版本')}",
                    "模型版本": order.get("模型版本"),
                    "模型标识": order.get("模型标识"),
                    "工件标识": order.get("工件标识"),
                    "签收时间": ts, "交回时间": ts, "来源": "恢复旧工件",
                }
                order["签收"] = signoff
                order["签收状态"] = "已签收"
                order["执行记录"].append({
                    "执行号": f"EXEC-{order['申请编号']}", "签收号": signoff["签收号"],
                    "模型版本": signoff["模型版本"], "模型标识": signoff["模型标识"],
                    "工件标识": signoff["工件标识"], "执行器": signoff["执行器"],
                    "状态": "已签收", "时间": ts, "有效": True,
                })
            else:
                order["签收"]["工件标识"] = _s(order["签收"].get("工件标识") or order.get("工件标识"))
                order["签收"]["模型版本"] = _s(order["签收"].get("模型版本") or order.get("模型版本"))
            order["冲突"] = None
            order["工件错位"] = False
            order["恢复记录"] = {"时间": ts, "操作人": operator,
                                "恢复模型": order.get("模型版本"), "恢复工件": order.get("工件标识")}
            if order.get("结果"):
                self._set_phase(order, "has_result")
            else:
                self._set_phase(order, "waiting")
            _timeline(order, "恢复旧工件",
                      f"值班人 {operator} 按原签收恢复 {order['模型版本']} 旧工件 "
                      f"{order.get('工件标识')} 与本单归因；同正文新案的 v2 结果不得覆盖该件", operator)
            self._event(snap, "恢复旧工件", f"申请 {order['申请编号']} 恢复 {order['模型版本']} 旧工件", operator, _s(order.get("申请编号")))
            decision, checks = self._reclaim_decision(order)
            return {"ok": True, "decision": decision, "checks": checks,
                    "message": f"已恢复原申请的 {order['模型版本']} 旧工件与归因，当前核对结论为「{decision}」",
                    "order": order}

    # ------------------------------------------------------------------
    # 人工复核：只接受真正受理的结果
    # ------------------------------------------------------------------
    def create_review(self, payload: dict[str, Any]) -> dict[str, Any]:
        ref = _s(_pick(payload, "申请编号", "order_no", "预测编号", "flow_order_no"))
        reviewer = _s(_pick(payload, "复核人员", "reviewer", "复核人")) or "复核员"
        opinion = _s(_pick(payload, "复核意见", "opinion"))
        final_category = _s(_pick(payload, "最终类别", "final_category", "正确类别"))
        with store.write_all(ALL_COLLECTIONS) as snap:
            orders = snap[ORDER_COLLECTION]
            reviews = snap[REVIEW_COLLECTION]
            order = _find_by_ref(orders, ref, ("申请编号", "请求标识", "order_no")) if ref else None
            if order is None:
                return {"ok": False, "code": "ORDER_NOT_FOUND",
                        "message": f"未找到预测申请 {ref}，无法发起复核"}
            result = order.get("结果")
            if not result or not _s(result.get("预测类别")):
                return {"ok": False, "code": "NO_ACCEPTED_RESULT",
                        "message": f"人工复核只能按真正受理的结果继续：申请 {order['申请编号']} 当前为「{order.get('流转状态')}」，"
                                   f"尚无已回传的实际结果，不能发起复核",
                        "order": self.order_summary(order)}
            ts = now_ts()
            review_no = _biz_no("REVI", reviews, "登记编号")
            review = {
                "id": _next_id(reviews),
                "status": "待确认",
                "pending": True,
                "abnormal": False,
                "预测编号": order["申请编号"],
                "复核人员": reviewer,
                "复核意见": opinion or f"核对 {result.get('模型版本')} 签收身份与实际类目「{result.get('预测类别')}」",
                "最终类别": final_category or _s(result.get("预测类别")),
                "登记编号": review_no,
                "负责人": _s(_pick(payload, "负责人", "owner")) or reviewer,
                "附注": _s(_pick(payload, "附注", "remark")),
                # 复核快照：版本身份与实际类目在发起时冻结
                "复核编号": review_no,
                "申请编号": order["申请编号"],
                "签收号": _s((order.get("签收") or {}).get("签收号")),
                "模型版本快照": _s(result.get("模型版本")),
                "模型标识快照": _s(result.get("模型标识")),
                "工件标识快照": _s(result.get("工件标识")),
                "实际类目": _s(result.get("预测类别")),
                "置信度": _s(result.get("置信度")),
                "创建时间": ts,
            }
            reviews.append(review)
            order.setdefault("复核编号", []).append(review_no)
            if order.get("阶段") == "has_result":
                self._set_phase(order, "reviewing")
            _timeline(order, "发起人工复核",
                      f"{reviewer} 为 {result.get('模型版本')} 结果「{result.get('预测类别')}」发起复核 {review_no}，版本/类目已快照",
                      reviewer)
            self._event(snap, "发起复核",
                        f"复核 {review_no} 关联申请 {order['申请编号']}：{result.get('模型版本')} / {result.get('预测类别')}",
                        reviewer, review_no)
            return {"ok": True, "message": f"已为申请 {order['申请编号']} 的 {result.get('模型版本')} 结果发起复核 {review_no}（实际类目：{result.get('预测类别')}）",
                    "review": review}

    def confirm_review(self, ref: Any, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = payload or {}
        operator = _s(_pick(payload, "复核人员", "operator", "approver")) or "复核员"
        with store.write_all(ALL_COLLECTIONS) as snap:
            reviews = snap[REVIEW_COLLECTION]
            orders = snap[ORDER_COLLECTION]
            predictions = snap[PREDICTION_COLLECTION]
            review = _find_by_ref(reviews, ref, ("登记编号", "复核编号"))
            if review is None and str(ref).isdigit():
                review = next((r for r in reviews if int(r.get("id", -1)) == int(ref)), None)
            if review is None:
                return {"ok": False, "code": "REVIEW_NOT_FOUND", "message": f"复核单 {ref} 不存在"}
            order = _find_by_ref(orders, _s(review.get("申请编号") or review.get("预测编号")),
                                 ("申请编号", "请求标识", "order_no"))
            if order is None:
                return {"ok": False, "code": "ORDER_NOT_FOUND", "message": f"复核 {review.get('登记编号')} 未关联有效预测申请"}
            result = order.get("结果")
            if not result:
                return {"ok": False, "code": "NO_ACCEPTED_RESULT",
                        "message": "关联申请尚无真正受理的结果，复核不能确认"}
            if review.get("模型版本快照") and _s(review.get("模型版本快照")) != _s(result.get("模型版本")):
                return {"ok": False, "code": "REVIEW_IDENTITY_MISMATCH",
                        "message": f"复核快照版本 {review.get('模型版本快照')} 与结果版本 {result.get('模型版本')} 不一致，禁止确认"}
            final_category = _s(_pick(payload, "最终类别", "final_category")) or _s(review.get("最终类别")) or _s(result.get("预测类别"))
            ts = now_ts()
            review["status"] = "已确认"
            review["pending"] = False
            review["最终类别"] = final_category
            review["确认时间"] = ts
            review["复核结论"] = f"版本 {result.get('模型版本')} 与签收身份一致；实际类目核定为「{final_category}」"
            result["复核最终类别"] = final_category
            self._set_phase(order, "reviewed")
            # 同一事务回写通用 prediction 投影的复核状态
            pred = next((p for p in predictions if _s(p.get("登记编号")) == _s(order.get("申请编号"))), None)
            if pred is not None:
                pred["status"] = "已确认"
                pred["pending"] = False
                pred["复核最终类别"] = final_category
            _timeline(order, "复核确认", f"{operator} 确认复核 {review.get('登记编号')}：{result.get('模型版本')} / 核定类目「{final_category}」", operator)
            self._event(snap, "复核确认", f"复核 {review.get('登记编号')} 已确认，最终类别 {final_category}", operator, _s(review.get("登记编号")))
            return {"ok": True, "message": f"复核 {review.get('登记编号')} 已确认：{result.get('模型版本')} 结果核定为「{final_category}」",
                    "review": review, "order": self.order_summary(order)}

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------
    @staticmethod
    def _set_phase(order: dict[str, Any], phase: str) -> None:
        order["阶段"] = phase
        label = PHASE_LABELS.get(phase, phase)
        order["流转状态"] = label
        order["status"] = label

    @staticmethod
    def _event(snap: dict[str, list[dict[str, Any]]], event_type: str, detail: str,
               operator: str, ref: str) -> None:
        events = snap[EVENT_COLLECTION]
        events.append({
            "id": _next_id(events),
            "时间": now_ts(),
            "事件类型": event_type,
            "说明": detail,
            "操作人": operator,
            "关联对象": ref,
        })


flow_service = FlowService()
