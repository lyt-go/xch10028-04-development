"""暴露判定引擎的纯内存断言：截止线、重合去重、材质阈值、排除原因。

运行：cd /workspace/backend && .venv/bin/python /workspace/scripts/check_engine.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, "/workspace/backend")

from app.services.exposure import evaluate_exposure, policy_for_material, parse_dt  # noqa: E402

FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(("PASS" if cond else "FAIL"), "-", name, ("| " + detail if detail else ""))
    if not cond:
        FAILS.append(name)


move = {
    "移交单号": "MOVE-97",
    "遗物编号": "ARTI-0971",
    "器物名称": "彩绘陶盆",
    "材质类别": "彩陶（彩绘陶）",
    "调出库位": "A库",
    "调入库位": "修复室",
    "调出时间": "2026-12-03 14:00",
}
artifact = {"遗物编号": "ARTI-0971", "器物名称": "彩绘陶盆", "遗物类型": "彩陶"}

readings = [
    {"id": 1, "读数编号": "R1", "保存空间": "A库", "开始时间": "2026-12-03 09:00",
     "结束时间": "2026-12-03 09:30", "湿度读数": "52%RH", "上报时间": "2026-12-03 09:35"},
    {"id": 2, "读数编号": "R2", "保存空间": "A库", "开始时间": "2026-12-03 11:00",
     "结束时间": "2026-12-03 11:20", "湿度读数": "68%RH", "上报时间": "2026-12-03 11:25"},
    # 迟到补报：13:30-14:00 高湿，恰好到调出点
    {"id": 3, "读数编号": "R3-LATE", "保存空间": "库房A", "开始时间": "2026-12-03 13:30",
     "结束时间": "2026-12-03 14:00", "湿度读数": "88%RH", "上报时间": "2026-12-03 14:22"},
    # 新增离库前高湿，与 R3 重合 13:40-13:55（被包含），不得重复计时长
    {"id": 4, "读数编号": "R4-OVERLAP", "保存空间": "A库", "开始时间": "2026-12-03 13:40",
     "结束时间": "2026-12-03 13:55", "湿度读数": "90%RH", "上报时间": "2026-12-03 23:20"},
    # 新增离库后 A 库高湿：完全在 14:00 之后，必须排除
    {"id": 5, "读数编号": "R5-AFTER", "保存空间": "A库", "开始时间": "2026-12-03 14:10",
     "结束时间": "2026-12-03 14:40", "湿度读数": "92%RH", "上报时间": "2026-12-03 23:21"},
    # 其他库位读数与本件无关
    {"id": 6, "读数编号": "R6-B", "保存空间": "库房B", "开始时间": "2026-12-03 13:00",
     "结束时间": "2026-12-03 15:00", "湿度读数": "99%RH", "上报时间": "2026-12-03 15:00"},
]

ev = evaluate_exposure(artifact=artifact, handover=move, readings=readings)

check("材质阈值识别为彩陶", ev["material"]["key"] == "painted_pottery",
      f"threshold={ev['material']['humidity_threshold_pct']} limit={ev['material']['duration_limit_minutes']}")
check("归一化库位 库房A -> A库", ev["legs"][0]["space"] == "A库")
check("判定超阈值", ev["level"] == "breach", ev["level_label"])
check("重合区间并集时长=30分钟（不是30+15）", ev["metrics"]["high_union_minutes"] == 30.0,
      f"got {ev['metrics']['high_union_minutes']}")
check("高湿段只有1段且成员含R3/R4", len(ev["high_segments"]) == 1
      and set(ev["high_segments"][0]["reading_ids"]) == {3, 4},
      str(ev["high_segments"]))
check("触发段为 13:30-14:00 A库",
      ev["trigger_segment"]["start"] == "2026-12-03 13:30"
      and ev["trigger_segment"]["end"] == "2026-12-03 14:00"
      and ev["trigger_segment"]["space"] == "A库",
      str(ev["trigger_segment"]))
check("复查责任库位 A库且有责任人", ev["recheck"] and ev["recheck"]["space"] == "A库"
      and "保管员M" in ev["recheck"]["owner"], str(ev.get("recheck")))
excluded_codes = {e["code"] for e in ev["excluded_readings"]}
check("离库后读数 R5 被排除", "R5-AFTER" in excluded_codes, str(excluded_codes))
r5 = next(e for e in ev["excluded_readings"] if e["code"] == "R5-AFTER")
check("R5 排除原因点明14:00截止线", "14:00" in r5["reason"] and "不得累计" in r5["reason"], r5["reason"])
check("B库读数因库位不符被排除", "R6-B" in excluded_codes)
check("归因读数为4条（R1-R4）", ev["metrics"]["attributed_count"] == 4,
      str([i["code"] for i in ev["attributed_readings"]]))
check("峰值取归因段 90%RH", ev["metrics"]["high_peak_rh"] == 90.0, str(ev["metrics"]))

# v1 快照：只看 14:00 前上报的读数（R1/R2；R3 14:22 上报被排除）
v1 = evaluate_exposure(artifact=artifact, handover=move, readings=readings,
                       reported_by=parse_dt("2026-12-03 14:00"))
check("v1 冻结评估为 safe", v1["level"] == "safe" and v1["metrics"]["high_union_minutes"] == 0,
      f"level={v1['level']} minutes={v1['metrics']['high_union_minutes']}")
v1_excluded = {e["code"] for e in v1["excluded_readings"]}
check("v1 中迟到的 R3 按上报截止排除", "R3-LATE" in v1_excluded, str(v1_excluded))

# 跨截止点区间裁剪：13:50-14:10 高湿只能计 10 分钟
clip_readings = [
    {"id": 10, "读数编号": "CROSS", "保存空间": "A库", "开始时间": "2026-12-03 13:50",
     "结束时间": "2026-12-03 14:10", "湿度读数": "90%RH", "上报时间": "2026-12-03 14:15"},
]
cev = evaluate_exposure(artifact=artifact, handover=move, readings=clip_readings)
cross = cev["attributed_readings"][0]
check("跨调出点区间被裁剪到14:00（10分钟）", cross["duration_minutes"] == 10.0
      and cross["clipped_at_boundary"] is True and cross["end"] == "2026-12-03 14:00",
      str(cross))
check("裁剪后10分钟未超20分钟阈值 -> watch", cev["level"] == "watch", cev["level"])

# 材质差异：同样 30 分钟高湿，普通陶阈值 80 / 60 分钟 -> 不超
pot = {"遗物编号": "X", "器物名称": "陶豆", "遗物类型": "陶器"}
pot_move = dict(move, 移交单号="MOVE-OTHER", 器物名称="陶豆", 材质类别="普通陶器")
pev = evaluate_exposure(artifact=pot, handover=pot_move, readings=readings[:3])
check("普通陶材质阈值更宽（30分钟<60）-> watch 而非 breach", pev["level"] == "watch",
      f"{pev['level']} policy={pev['material']['key']} minutes={pev['metrics']['high_union_minutes']}")

print()
if FAILS:
    print(f"ENGINE CHECKS FAILED: {len(FAILS)} -> {FAILS}")
    sys.exit(1)
print("ALL ENGINE CHECKS PASSED")
