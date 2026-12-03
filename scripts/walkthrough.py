#!/usr/bin/env python3
"""MOVE-97 / ARTI-0971 / FX-0971 修复移交风险全流程核对脚本（纯标准库）。

用法：python3 /workspace/scripts/walkthrough.py [BASE_URL]
默认 http://127.0.0.1:8000

它按任务要求实际驱动接口完成：
  1. 修复室领取 MOVE-97 申请；
  2. 补一份离库前高湿读数（与 13:30-14:00 重合）和一份离库后读数（14:10-14:40）；
  3. 重新判定风险单，核对拉起后续处理的段、复查责任库位、新旧结论版本；
  4. 验证不可逆处理闸门拦截 -> A库复查 -> 风险闭环 -> 放行；
  5. 凭风险单先接收并受限操作，核对接收前后保管责任。
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"
FAILS: list[str] = []
EVIDENCE: list[str] = []


def call(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{BASE}{path}", data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read().decode("utf-8"))
        except Exception:
            return exc.code, {"ok": False, "message": f"HTTP {exc.code}"}


def check(name: str, cond: bool, detail: str = "") -> bool:
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f"  -- {detail}" if detail else ""))
    if not cond:
        FAILS.append(name)
    return cond


def section(title: str) -> None:
    print(f"\n===== {title} =====")


# 0. 健康检查
st, health = call("GET", "/api/health")
check("后端健康检查", st == 200 and health.get("ok") is True, str(health))
check("新模块已注册（21个）", health.get("modules") == 21, f"modules={health.get('modules')}")

# 1. 找到 MOVE-97 与 FX-0971
st, page = call("GET", "/api/repair_handover?keyword=MOVE-97&size=50")
moves = [r for r in page.get("items", []) if r.get("移交单号") == "MOVE-97"]
check("存在 MOVE-97 移交单", len(moves) == 1)
move = moves[0]
MID = move["id"]
check("MOVE-97 初始状态为 申请已受理", move["status"] == "申请已受理", move["status"])
check("MOVE-97 关联 ARTI-0971 / A库 / 14:00",
      move["遗物编号"] == "ARTI-0971" and move["调出库位"] == "A库"
      and move["调出时间"] == "2026-12-03 14:00",
      f"{move['遗物编号']} {move['调出库位']} {move['调出时间']}")

st, pack = call("GET", "/api/risk-sheet/by-move/MOVE-97")
check("风险单查询 200", st == 200)
sheet = pack["sheet"]
SID = sheet["id"]
ev0 = pack["evaluation"]
check("风险单编号 FX-0971 且关联实物+交班",
      sheet["风险单号"] == "FX-0971" and sheet["关联遗物"] == "ARTI-0971"
      and sheet["关联移交单"] == "MOVE-97")
check("v1 为移交时冻结的 safe 结论",
      len(sheet["结论版本"]) == 1 and sheet["结论版本"][0]["level"] == "safe",
      str([(v["version"], v["level"]) for v in sheet["结论版本"]]))
check("当前实时判定已被迟到的13:30-14:00高湿推到超阈值",
      ev0["level"] == "breach" and ev0["metrics"]["high_union_minutes"] == 30.0,
      f"level={ev0['level']} minutes={ev0['metrics']['high_union_minutes']}")
check("初始查询即指明 A库 承担复查",
      ev0["recheck"]["space"] == "A库" and "保管员M" in ev0["recheck"]["owner"],
      str(ev0["recheck"]))
EVIDENCE.append(f"初始实时结论：{ev0['conclusion']}")

# 2. 修复室领取 MOVE-97 申请（走通用动作接口，与前端工作台一致）
st, res = call("POST", f"/api/repair_handover/{MID}/actions", {
    "action": "领取申请", "operator": "修复师沈砚",
    "remark": "修复室认领 MOVE-97 移交申请，准备凭 FX-0971 接收"})
check("领取申请动作 ok", res.get("ok") is True, res.get("message", ""))
st, page = call("GET", "/api/repair_handover?keyword=MOVE-97&size=50")
move = next(r for r in page["items"] if r["移交单号"] == "MOVE-97")
check("领取后状态=修复室已领取，领取人=沈砚",
      move["status"] == "修复室已领取" and move.get("领取人") == "修复师沈砚",
      f"{move['status']} / {move.get('领取人')}")
check("领取后尚未接收：保管责任仍在 A库",
      call("GET", f"/api/handovers/by-code/MOVE-97")[1]["custody"]["当前责任方"] == "A库")

# 3. 补两份读数：离库前高湿（与迟到段重合）+ 离库后 A库高湿
pre_reading = {
    "读数编号": "MANUAL-0971-PRE",
    "保存空间": "A库",
    "开始时间": "2026-12-03 13:40",
    "结束时间": "2026-12-03 13:55",
    "湿度读数": "90%RH",
    "温度读数": "20.4°C",
    "上报时间": "2026-12-03 23:20",
    "读数来源": "人工补录",
    "采集设备": "便携式温湿度计（核对）",
    "记录人": "保管员M",
    "备注说明": "修复移交核对补录：离库前高湿，与传感器13:30-14:00段重合，用于验证重合去重。",
}
post_reading = {
    "读数编号": "MANUAL-0971-POST",
    "保存空间": "A库",
    "开始时间": "2026-12-03 14:10",
    "结束时间": "2026-12-03 14:40",
    "湿度读数": "92%RH",
    "温度读数": "20.8°C",
    "上报时间": "2026-12-03 23:21",
    "读数来源": "人工补录",
    "采集设备": "便携式温湿度计（核对）",
    "记录人": "保管员M",
    "备注说明": "修复移交核对补录：离库后A库读数，用于验证14:00截止线不得累计给ARTI-0971。",
}
st, r1 = call("POST", "/api/env_exposure", {"values": pre_reading})
check("补录离库前高湿读数成功", r1.get("ok") is True, r1.get("message", ""))
st, r2 = call("POST", "/api/env_exposure", {"values": post_reading})
check("补录离库后读数成功", r2.get("ok") is True, r2.get("message", ""))
PRE_ID, POST_ID = r1["entry"]["id"], r2["entry"]["id"]

# 4. 按实物核对暴露判定（核心不变量）
st, exp_pack = call("GET", "/api/artifact-exposure/ARTI-0971?move_code=MOVE-97")
ev = exp_pack["evaluation"]
check("材质阈值按彩陶判定（RH75 / 20分钟）",
      ev["material"]["key"] == "painted_pottery"
      and ev["material"]["humidity_threshold_pct"] == 75.0
      and ev["material"]["duration_limit_minutes"] == 20.0,
      ev["material"]["label"])
check("重合读数只算一段：高湿并集=30分钟（R3整段30 + R4被包含15，不重复）",
      ev["metrics"]["high_union_minutes"] == 30.0,
      f"union={ev['metrics']['high_union_minutes']} segments={[s['duration_minutes'] for s in ev['high_segments']]}")
check("并集段成员包含迟到传感器段与重合补录段",
      set(ev["high_segments"][0]["reading_codes"]) == {"A-SENSOR-0303-LATE", "MANUAL-0971-PRE"},
      str(ev["high_segments"][0]["reading_codes"]))
check("拉起后续处理的段 = A库 13:30-14:00",
      ev["trigger_segment"]["space"] == "A库"
      and ev["trigger_segment"]["start"] == "2026-12-03 13:30"
      and ev["trigger_segment"]["end"] == "2026-12-03 14:00",
      f"{ev['trigger_segment']['space']} {ev['trigger_segment']['start']}-{ev['trigger_segment']['end']}")
excluded = {e["code"]: e for e in ev["excluded_readings"]}
check("离库后14:10-14:40读数被截止线排除", "MANUAL-0971-POST" in excluded,
      excluded.get("MANUAL-0971-POST", {}).get("reason", ""))
check("排除原因明确14:00之后不得累计",
      "14:00" in excluded["MANUAL-0971-POST"]["reason"] and "ARTI-0971" in excluded["MANUAL-0971-POST"]["reason"])
check("B库等无关库位不参与（本场景读数均A库；归因数=4条离库前）",
      ev["metrics"]["attributed_count"] == 4, f"attributed={ev['metrics']['attributed_count']}")
check("结论为超阈值", ev["level"] == "breach")
check("查询可见复查承担库位=A库/保管员M",
      exp_pack["gate"] is not None and ev["recheck"]["space"] == "A库"
      and "保管员M" in ev["recheck"]["owner"])
EVIDENCE.append(f"补读数后判定：{ev['conclusion']}")

# 原读数不可变：种子迟到行仍是原值原时段
st, page = call("GET", "/api/env_exposure?keyword=A-SENSOR-0303-LATE&size=50")
late = next(r for r in page["items"] if r["读数编号"] == "A-SENSOR-0303-LATE")
check("原迟到读数行未被改写（13:30-14:00 / 88%RH / 14:22上报）",
      late["开始时间"] == "2026-12-03 13:30" and late["结束时间"] == "2026-12-03 14:00"
      and late["湿度读数"] == "88%RH" and late["上报时间"] == "2026-12-03 14:22",
      str({k: late.get(k) for k in ("开始时间", "结束时间", "湿度读数", "上报时间")}))

# 5. 重新判定 -> 追加 v2，新旧结论可区分
st, res = call("POST", f"/api/risk-sheet/{SID}/reassess", {
    "operator": "修复师沈砚", "remark": "修复室领取并补录两份核对读数后重新判定"})
check("重新判定 ok", res.get("ok") is True, res.get("message", ""))
v2 = res["sheet"]["结论版本"][-1]
check("新增 v2 版本且结论为超阈值", v2["version"] == 2 and v2["level"] == "breach",
      f"v2 level={v2['level']} minutes={v2['metrics']['high_union_minutes']}")
check("v2 同样按并集30分钟判定", v2["metrics"]["high_union_minutes"] == 30.0)

st, detail = call("GET", f"/api/risk-sheet/{SID}")
sheet = detail["sheet"]
versions = sheet["结论版本"]
check("办理记录可区分新旧结论：保留 v1(safe) 与 v2(breach)",
      len(versions) == 2 and versions[0]["level"] == "safe" and versions[1]["level"] == "breach")
check("v1 冻结快照仍是0分钟且只含原两条读数",
      versions[0]["metrics"]["high_union_minutes"] == 0
      and versions[0]["attributed_reading_ids"] == [1, 2])
check("风险单顶层已刷新为超阈值待复查，责任库位 A库",
      sheet["status"] == "超阈值待复查" and sheet["复查责任库位"] == "A库"
      and "保管员M" in sheet["复查承担人"] and sheet["复查状态"] == "待库位复查",
      f"{sheet['status']} / {sheet['复查责任库位']} / {sheet['复查状态']}")
log_events = [r["event"] for r in sheet["办理记录"]]
check("办理记录包含开单/补报/领取/重新判定",
      any("开立" in e for e in log_events) and any("补报" in e for e in log_events)
      and any("领取" in e for e in log_events) and any("v2" in e for e in log_events),
      str(log_events))

# 6. 找到 ARTI-0971 的修复档案，验证不可逆闸门
st, page = call("GET", "/api/restoration_record?keyword=ARTI-0971&size=50")
rrows = [r for r in page["items"] if r.get("修复对象") == "ARTI-0971"]
check("存在 ARTI-0971 修复档案", len(rrows) == 1)
RID = rrows[0]["id"]

st, blocked = call("POST", f"/api/restoration_record/{RID}/actions", {
    "action": "实施不可逆处理", "operator": "修复师沈砚",
    "remark": "拟对彩绘层做加固（不可逆）"})
check("风险单未闭环时不可逆处理被拦截（ok=False）", blocked.get("ok") is False)
msg = blocked.get("message", "")
check("拦截信息点名风险单 FX-0971", "FX-0971" in msg, msg[:120])
check("拦截信息指明 A库复查", "A库" in msg and "复查" in msg, msg[:160])
st, page = call("GET", f"/api/restoration_record/{RID}")
check("被拦截后修复档案状态仍为 待修复（未跳单、未执行）", page["status"] == "待修复", page["status"])

# 7. 本次能否先接收并受限操作
st, recv = call("POST", f"/api/handover/{MID}/receive", {
    "operator": "修复师沈砚",
    "remark": "凭 FX-0971 先行接收；超阈段待 A库复查闭环",
    "risk_sheet_id": SID})
check("凭风险单接收成功（不因超阈拒绝接收）", recv.get("ok") is True, recv.get("message", ""))
hm = recv["handover"]
check("移交单状态=已接收", hm["status"] == "已接收", hm["status"])
check("本次为受限接收", hm.get("受限接收") is True)
check("受限清单包含允许的建档/影像/非接触/控湿",
      any("建档" in x for x in recv["restrictions"]["allowed_operations"])
      and any("非接触" in x for x in recv["restrictions"]["allowed_operations"])
      and any("环境调控" in x for x in recv["restrictions"]["allowed_operations"]),
      str(recv["restrictions"]["allowed_operations"]))
check("受限期间不可逆处理在禁止清单",
      "实施不可逆处理" in recv["restrictions"]["blocked_operations"])
cust = recv["custody"]
check("接收前保管责任=A库/保管员M",
      cust["接收前"]["责任方"].startswith("A库") and "保管员M" in cust["接收前"]["责任人"],
      str(cust["接收前"]))
check("接收后保管责任=修复室/沈砚",
      cust["当前责任方"] == "修复室" and cust["当前责任人"] == "修复师沈砚"
      and cust["状态"].startswith("已接收"), str(cust))
EVIDENCE.append(f"接收结论：{recv['message']}")

# 接收后允许的受限/可逆操作：开始修复（仅建档与方案阶段，跨模块校验遗物已入库）
st, start = call("POST", f"/api/restoration_record/{RID}/actions", {
    "action": "开始修复", "operator": "修复师沈砚",
    "remark": "受限阶段：建档、影像、非接触检查与环境调控，不做不可逆处理"})
check("受限操作（开始修复/建档阶段）放行", start.get("ok") is True, start.get("message", ""))

# 8. 闭环路径：A库复查登记 -> 仍拦截 -> 修复方闭环 -> 放行
st, recheck = call("POST", f"/api/risk-sheet/{SID}/recheck", {
    "operator": "保管员M（A库库位责任人）",
    "conclusion": "复查确认 A库 2026-12-03 13:30-14:00 传感器高湿88%RH属实，"
                   "时段与MOVE-97离库前窗口重合；已对A库该库位除湿并校准S-A-07；"
                   "14:10-14:40补录读数发生在调出后，与ARTI-0971无关。"})
check("A库复查登记成功", recheck.get("ok") is True, recheck.get("message", ""))
st, detail = call("GET", f"/api/risk-sheet/{SID}")
check("复查后状态=复查完成待确认，结论版本仍为2个（复查不改写风险结论）",
      detail["sheet"]["status"] == "复查完成待确认"
      and len(detail["sheet"]["结论版本"]) == 2
      and detail["sheet"]["复查状态"] == "复查完成")

st, blocked2 = call("POST", f"/api/restoration_record/{RID}/actions", {
    "action": "实施不可逆处理", "operator": "修复师沈砚"})
check("仅库位复查、风险单未闭环时仍拦截", blocked2.get("ok") is False, blocked2.get("message", "")[:100])

st, close = call("POST", f"/api/risk-sheet/{SID}/close", {
    "operator": "修复师沈砚",
    "remark": "已核对A库复查结论与受限处置方案，风险单闭环后实施彩绘层加固"})
check("修复方闭环放行成功", close.get("ok") is True, close.get("message", ""))
st, detail = call("GET", f"/api/risk-sheet/{SID}")
check("风险单状态=已闭环", detail["sheet"]["status"] == "已闭环"
      and detail["sheet"]["处置状态"] == "已闭环")

st, allowed = call("POST", f"/api/restoration_record/{RID}/actions", {
    "action": "实施不可逆处理", "operator": "修复师沈砚",
    "remark": "FX-0971已闭环，按加固方案实施彩绘层不可逆处理"})
check("闭环后不可逆处理放行", allowed.get("ok") is True, allowed.get("message", ""))
st, page = call("GET", f"/api/restoration_record/{RID}")
check("修复档案进入修复中且留有闸门放行记录",
      page["status"] == "修复中"
      and any(g.get("result") == "放行" and g.get("risk_sheet") == "FX-0971"
              for g in page.get("风险闸门记录", [])),
      f"status={page['status']} gates={page.get('风险闸门记录')}")

# 9. 最终可追溯性核对
st, final = call("GET", f"/api/risk-sheet/{SID}")
fs = final["sheet"]
check("最终办理记录完整（开单/v1/补报/受理/领取/v2重判/接收/复查/闭环）",
      len(fs["办理记录"]) >= 8, f"{len(fs['办理记录'])} 条")
check("新旧风险结论始终可区分（v1 safe 冻结、v2 breach 留存）",
      fs["结论版本"][0]["level"] == "safe" and fs["结论版本"][1]["level"] == "breach"
      and fs["结论版本"][0]["conclusion"] != fs["结论版本"][1]["conclusion"])
st, hp = call("GET", "/api/handovers/by-code/MOVE-97")
check("交班单最终保管视图：修复室沈砚负责",
      hp["custody"]["当前责任方"] == "修复室" and hp["custody"]["当前责任人"] == "修复师沈砚")
check("交班单流转记录覆盖领取与受限接收",
      any("领取" in x["action"] for x in hp["handover"]["流转记录"])
      and any("接收" in x["action"] for x in hp["handover"]["流转记录"]))

# 10. 通用模块列表接口对新模块可用
for key in ("env_exposure", "repair_handover", "handover_risk"):
    st, p = call("GET", f"/api/{key}?size=50")
    check(f"通用列表 /api/{key} 可用", st == 200 and p.get("total", 0) >= 1, f"total={p.get('total')}")

print("\n########## 场景核对结论 ##########")
for line in EVIDENCE:
    print("•", line)
print("\n--- 三个核对问题的答案 ---")
print("Q1 风险单为哪一段拉起后续处理：A库 2026-12-03 13:30-14:00 的迟到补报高湿段"
      "（88%RH，与13:40-13:55补录重合，并集去重后30分钟 > 彩陶阈值20分钟）；"
      "14:10-14:40离库后读数被14:00调出截止线排除，不触发。")
print("Q2 本次能否先接收并受限操作：能。凭FX-0971关联ARTI-0971与MOVE-97办理受限接收，"
      "建档/影像/非接触检查/控湿等可先行；不可逆处理被闸门拦截，"
      "经A库复查+风险单闭环后放行。")
print("Q3 接收前后保管责任：领取申请不转移责任，接收签收前为A库（保管员M）；"
      "凭单接收后转移至修复室（修复师沈砚）。")

print(f"\n结果：{len(FAILS)} 项失败" if FAILS else "\n全部核对断言通过 ✅")
sys.exit(1 if FAILS else 0)
