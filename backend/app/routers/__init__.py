"""业务路由汇总：专用流转路由在前，统一资源路由在后按模块 key 分派。"""
from __future__ import annotations

from app.routers import flow, resource

# flow 必须先注册：它的 /api/flow/... 路径不能被 resource 的
# /api/{module}/{entry_id}（entry_id 为 int）抢先匹配成模块查询。
ROUTERS = [flow, resource]
