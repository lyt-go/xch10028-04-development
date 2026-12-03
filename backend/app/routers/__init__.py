"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import handover, resource

# 专用领域路由必须排在通用资源路由之前：/api/risk-sheet/{id} 等固定前缀
# 若被 /api/{module}/{entry_id} 抢先匹配，会按未知模块 404。
ROUTERS = [handover, resource]
