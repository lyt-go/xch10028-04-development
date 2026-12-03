"""温湿度时段读数模块：带开始/结束时间的库房传感器记录或人工补录。

与 ``conservation_env`` 的按空间日级汇总不同，本模块保存可参与“实物×保管
时段”归因的区间读数，是 ``app.services.exposure`` 判定引擎的数据源。
新增读数只追加、不修改历史行；迟到补报通过 ``读数来源`` 与 ``上报时间`` 标识。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.exposure import parse_dt, parse_rh
from app.store import store


class EnvExposureService(BaseModuleService):
    MODULE = "env_exposure"
    ENTITY = "时段读数"
    LIST_FIELDS = [
        "读数编号", "保存空间", "开始时间", "结束时间", "湿度读数",
        "温度读数", "上报时间", "读数来源", "采集设备", "记录人", "备注说明",
    ]
    REQUIRED_FIELDS = ["读数编号", "保存空间", "开始时间", "结束时间", "湿度读数"]
    STATUS_ORDER = ["已上报", "已核验"]
    ACTION_RULES = {"核验读数": "已核验"}
    NEGATIVE_ACTIONS = []

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing

        start = parse_dt(values.get("开始时间"))
        end = parse_dt(values.get("结束时间"))
        if start is None or end is None:
            return None, ["开始时间/结束时间格式应为 YYYY-MM-DD HH:MM"]
        if end <= start:
            return None, ["结束时间必须晚于开始时间，时段读数需要有效区间"]
        rh = parse_rh(values.get("湿度读数"))
        if rh is None or not (0 <= rh <= 100):
            return None, ["湿度读数需为 0-100 的相对湿度百分数（如 88%RH）"]

        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field, "") for field in self.LIST_FIELDS})
        # 机器可读的归一化字段，供判定引擎与审计使用
        entry["湿度值"] = rh
        entry["开始时刻"] = start.strftime("%Y-%m-%d %H:%M")
        entry["结束时刻"] = end.strftime("%Y-%m-%d %H:%M")
        source = str(values.get("读数来源") or "传感器自动").strip()
        entry["读数来源"] = source
        entry["status"] = "已补报" if "补报" in source else "已上报"
        entry["pending"] = entry["status"] == "已上报"
        # 高湿初筛标记仅用于列表提示；是否越阈一律由材质引擎判定
        entry["abnormal"] = rh >= 75
        rows.append(entry)
        return entry, []

    def verify_reading(self, entry_id: int, operator: str | None = None,
                       remark: str | None = None) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在"
            entry["status"] = "已核验"
            entry["pending"] = False
            entry["核验人"] = operator or entry.get("记录人", "保管员")
            if remark:
                entry["备注说明"] = f"{entry.get('备注说明', '')}｜核验：{remark}".strip("｜")
            return entry, f"时段读数 {entry.get('读数编号')} 已核验"
