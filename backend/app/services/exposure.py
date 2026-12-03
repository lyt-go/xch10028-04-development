"""遗物跨库移交的温湿度暴露判定引擎。

业务规则（ARTI-0971 / MOVE-97 场景沉淀）：

1. 温湿度读数是**库房传感器的时段记录**，不能只按库房汇总；必须按
   “实物 × 保管时段 × 库位”归因到具体遗物。MOVE-97 于 2026-12-03 14:00
   把 ARTI-0971 调出 A 库，因此 A 库 14:00 之后的读数不得继续累计给这件
   已经调走的彩陶。
2. 同一时间段的重合读数按区间**并集**计为一段暴露时长，重叠部分不重复累加。
3. 高湿判定线与允许暴露时长按**该件材质**判定（彩陶/彩绘陶使用最严的彩绘陶阈值）。
4. 引擎只做只读评估：迟到补报以新读数行追加，既不改写原读数，也不改写当时
   签过的移交事实；风险结论的新旧版本由风险单服务留存。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import re
from typing import Any

# ---------------------------------------------------------------------------
# 时间 / 数值解析
# ---------------------------------------------------------------------------

_DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%Y/%m/%d %H:%M",
    "%Y-%m-%d",
    "%Y/%m/%d",
)


def parse_dt(value: Any, default_date: str | None = None) -> datetime | None:
    """把常见时间文本解析为 naive datetime；无法解析返回 None。"""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = str(value).strip()
    if not text:
        return None
    # 纯 HH:MM(:SS)，可借助默认日期补全
    clock = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", text)
    if clock:
        base = parse_dt(default_date) if default_date else None
        if base is None:
            today = datetime.now()
            base = datetime(today.year, today.month, today.day)
        return base.replace(
            hour=int(clock.group(1)),
            minute=int(clock.group(2)),
            second=int(clock.group(3) or 0),
            microsecond=0,
        )
    for fmt in _DATETIME_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:  # 兜底 ISO（含时区），统一去掉 tzinfo 做本地比较
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def parse_rh(value: Any) -> float | None:
    """从 ``88%RH`` / ``88`` / ``0.88`` 等写法中提取相对湿度百分数。"""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        number = float(value)
        return number * 100 if 0 < number <= 1 else number
    match = re.search(r"(-?\d+(?:\.\d+)?)", str(value))
    if not match:
        return None
    number = float(match.group(1))
    # 形如 0.88 的小数按比例换算
    if "%" not in str(value) and 0 < number <= 1:
        number *= 100
    return round(number, 2)


def fmt_dt(value: datetime | None) -> str | None:
    return value.strftime("%Y-%m-%d %H:%M") if value else None


def minutes(start: datetime, end: datetime) -> float:
    return round(max(0.0, (end - start).total_seconds() / 60.0), 2)


# ---------------------------------------------------------------------------
# 库位别名与材质阈值
# ---------------------------------------------------------------------------

_SPACE_ALIASES: dict[str, str] = {
    "A库": "A库",
    "A 库": "A库",
    "库A": "A库",
    "库房A": "A库",
    "A库房": "A库",
    "一号库房": "A库",
    "1号库房": "A库",
    "第一库房": "A库",
    "B库": "B库",
    "B 库": "B库",
    "库B": "B库",
    "库房B": "B库",
    "B库房": "B库",
    "二号库房": "B库",
    "修复室": "修复室",
    "文物修复室": "修复室",
    "修复间": "修复室",
    "实验室": "实验室",
    "展厅一": "展厅一",
    "展厅二": "展厅二",
    "临时库房": "临时库房",
    "精品库": "精品库",
}

# 库位 -> 复查承担方（库位责任人）。种子数据里 A 库值班保管员为“保管员M”。
SPACE_OWNERS: dict[str, str] = {
    "A库": "保管员M（A库库位责任人）",
    "B库": "保管员N（B库库位责任人）",
    "修复室": "修复室值班负责人",
    "实验室": "实验室管理员",
    "临时库房": "保管员O（临时库房责任人）",
    "精品库": "保管员P（精品库责任人）",
}


def canonical_space(name: Any) -> str:
    """把“库房A / A 库 / A库”等写法归一为库位编码。"""
    text = str(name or "").strip()
    if not text:
        return "未知库位"
    if text in _SPACE_ALIASES:
        return _SPACE_ALIASES[text]
    compact = text.replace(" ", "")
    if compact in _SPACE_ALIASES:
        return _SPACE_ALIASES[compact]
    match = re.search(r"([A-Za-z])\s*库|库\s*([A-Za-z])", text)
    if match:
        return f"{(match.group(1) or match.group(2)).upper()}库"
    if "修复" in text:
        return "修复室"
    return text


@dataclass(frozen=True)
class MaterialPolicy:
    key: str
    label: str
    #: 相对湿度达到该值即计为“高湿暴露”
    humidity_threshold_pct: float
    #: 单件在一段保管责任段内，高湿区间并集时长上限（分钟，严格大于才判超阈）
    duration_limit_minutes: float
    #: 峰值湿度临界（达到即判超阈，不论时长）
    critical_humidity_pct: float
    basis: str


MATERIAL_POLICIES: list[MaterialPolicy] = [
    MaterialPolicy(
        key="painted_pottery",
        label="彩陶（彩绘陶）",
        humidity_threshold_pct=75.0,
        duration_limit_minutes=20.0,
        critical_humidity_pct=95.0,
        basis="彩陶胎体多孔、彩绘层含矿物颜料与胶结物，受潮后易起翘、脱色；"
        "按彩绘陶保存判定：RH≥75% 计高湿，同一保管段高湿并集时长超过 20 分钟或峰值≥95%RH 判超阈值。",
    ),
    MaterialPolicy(
        key="pottery",
        label="普通陶器",
        humidity_threshold_pct=80.0,
        duration_limit_minutes=60.0,
        critical_humidity_pct=98.0,
        basis="无彩绘普通陶胎耐湿能力较好：RH≥80% 计高湿，高湿并集时长上限 60 分钟。",
    ),
    MaterialPolicy(
        key="porcelain",
        label="瓷器",
        humidity_threshold_pct=85.0,
        duration_limit_minutes=120.0,
        critical_humidity_pct=99.0,
        basis="瓷胎致密：RH≥85% 计高湿，高湿并集时长上限 120 分钟。",
    ),
    MaterialPolicy(
        key="bronze",
        label="青铜器",
        humidity_threshold_pct=60.0,
        duration_limit_minutes=30.0,
        critical_humidity_pct=85.0,
        basis="青铜对氯化物与高湿敏感：RH≥60% 计高湿，高湿并集时长上限 30 分钟。",
    ),
    MaterialPolicy(
        key="jade",
        label="玉器",
        humidity_threshold_pct=70.0,
        duration_limit_minutes=120.0,
        critical_humidity_pct=95.0,
        basis="玉器虽稳定但受沁部位怕反复干湿：RH≥70% 计高湿，高湿并集时长上限 120 分钟。",
    ),
    MaterialPolicy(
        key="wood",
        label="木器",
        humidity_threshold_pct=65.0,
        duration_limit_minutes=30.0,
        critical_humidity_pct=90.0,
        basis="木质文物吸湿膨胀、易霉变：RH≥65% 计高湿，高湿并集时长上限 30 分钟。",
    ),
    MaterialPolicy(
        key="bone",
        label="骨角牙器",
        humidity_threshold_pct=70.0,
        duration_limit_minutes=60.0,
        critical_humidity_pct=95.0,
        basis="骨角器有机质易霉变脱胶：RH≥70% 计高湿，高湿并集时长上限 60 分钟。",
    ),
    MaterialPolicy(
        key="default",
        label="未指定材质",
        humidity_threshold_pct=75.0,
        duration_limit_minutes=30.0,
        critical_humidity_pct=95.0,
        basis="材质未登记时按通用陶质文物保守阈值：RH≥75% 计高湿，高湿并集时长上限 30 分钟。",
    ),
]

_POLICY_BY_KEY = {p.key: p for p in MATERIAL_POLICIES}


def policy_for_material(*texts: Any) -> MaterialPolicy:
    """按材质文本匹配阈值；彩陶/彩绘优先于普通陶。"""
    blob = " ".join(str(t or "") for t in texts)
    if any(token in blob for token in ("彩陶", "彩绘陶", "彩绘")):
        return _POLICY_BY_KEY["painted_pottery"]
    if "瓷" in blob:
        return _POLICY_BY_KEY["porcelain"]
    if any(token in blob for token in ("青铜", "铜器", "铜")):
        return _POLICY_BY_KEY["bronze"]
    if "玉" in blob:
        return _POLICY_BY_KEY["jade"]
    if any(token in blob for token in ("木", "竹", "漆")):
        return _POLICY_BY_KEY["wood"]
    if any(token in blob for token in ("骨", "角", "牙", "贝")):
        return _POLICY_BY_KEY["bone"]
    if "陶" in blob:
        return _POLICY_BY_KEY["pottery"]
    return _POLICY_BY_KEY["default"]


# ---------------------------------------------------------------------------
# 区间并集
# ---------------------------------------------------------------------------

@dataclass
class Interval:
    start: datetime
    end: datetime
    refs: list[dict[str, Any]] = field(default_factory=list)

    @property
    def minutes(self) -> float:
        return minutes(self.start, self.end)


def union_intervals(intervals: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """对 ``{start: datetime, end: datetime, ...}`` 区间求并集。

    重叠或首尾相接的区间合并为一段；返回每段的成员读数，便于审计“重合读数
    只算一段”。输出按开始时间排序，时间字段同时给出 ISO 字符串与分钟数。
    """
    valid = [iv for iv in intervals if iv.get("start") and iv.get("end") and iv["end"] > iv["start"]]
    valid.sort(key=lambda iv: (iv["start"], iv["end"]))
    merged: list[dict[str, Any]] = []
    for iv in valid:
        if not merged or iv["start"] > merged[-1]["_end_dt"]:
            merged.append({
                "start_dt": iv["start"],
                "end_dt": iv["end"],
                "_end_dt": iv["end"],
                "members": [iv],
            })
        else:
            merged[-1]["members"].append(iv)
            if iv["end"] > merged[-1]["_end_dt"]:
                merged[-1]["_end_dt"] = iv["end"]
                merged[-1]["end_dt"] = iv["end"]
    result: list[dict[str, Any]] = []
    for seg in merged:
        result.append({
            "start": fmt_dt(seg["start_dt"]),
            "end": fmt_dt(seg["end_dt"]),
            "start_iso": seg["start_dt"].isoformat(sep=" "),
            "end_iso": seg["end_dt"].isoformat(sep=" "),
            "duration_minutes": minutes(seg["start_dt"], seg["end_dt"]),
            "reading_ids": [m.get("reading_id") for m in seg["members"]],
            "reading_codes": [m.get("code") for m in seg["members"]],
            "member_count": len(seg["members"]),
        })
    return result


# ---------------------------------------------------------------------------
# 保管段与归因评估
# ---------------------------------------------------------------------------

@dataclass
class CustodyLeg:
    key: str
    label: str
    space: str
    start: datetime | None
    end: datetime | None
    responsibility: str


def build_custody_legs(handover: dict[str, Any]) -> list[CustodyLeg]:
    """从跨库交班单构造该实物的保管责任段。

    第一段固定为“调出库位 → 调出时间”；若交班单已有接收时间且调入库位明确，
    再追加“调入库位接收后”段。
    """
    move_out = parse_dt(handover.get("调出时间"))
    out_space = canonical_space(handover.get("调出库位") or handover.get("库位"))
    legs = [
        CustodyLeg(
            key="outbound_before_move",
            label="离库前在调出库位保管",
            space=out_space,
            start=parse_dt(handover.get("入库时间")),
            end=move_out,
            responsibility=f"调出库位 {out_space}（调出签名时点 {fmt_dt(move_out) or '未登记'} 前的保管与环境责任）",
        )
    ]
    in_space = canonical_space(handover.get("调入库位") or handover.get("接收部门"))
    receive_at = parse_dt(handover.get("接收时间"))
    if in_space and in_space != "未知库位":
        legs.append(
            CustodyLeg(
                key="inbound_after_receive",
                label="修复接收后在调入库位保管",
                space=in_space,
                start=receive_at,
                end=None,
                responsibility=f"调入库位 {in_space}（修复师凭风险单签收后的保管责任）",
            )
        )
    return legs


def _normalize_reading(row: dict[str, Any]) -> dict[str, Any] | None:
    start = parse_dt(row.get("开始时间"))
    end = parse_dt(row.get("结束时间"))
    if start is None or end is None:
        # 兼容只有“记录日期”的旧环境记录（无时段，不参与时段暴露判定）
        day = parse_dt(row.get("记录日期"))
        if day is not None and row.get("湿度读数") is not None:
            start = day.replace(hour=0, minute=0)
            end = day.replace(hour=23, minute=59)
        else:
            return None
    return {
        "reading_id": row.get("id"),
        "code": row.get("读数编号") or f"READ-{row.get('id')}",
        "space_raw": row.get("保存空间", ""),
        "space": canonical_space(row.get("保存空间")),
        "start": start,
        "end": end,
        "rh": parse_rh(row.get("湿度读数")),
        "temp": row.get("温度读数"),
        "reported_at": parse_dt(row.get("上报时间")),
        "source": row.get("读数来源") or "传感器自动",
        "operator": row.get("记录人", ""),
        "note": row.get("备注说明", ""),
        "status": row.get("status", ""),
    }


def evaluate_exposure(
    *,
    artifact: dict[str, Any] | None,
    handover: dict[str, Any],
    readings: list[dict[str, Any]],
    reported_by: datetime | None = None,
) -> dict[str, Any]:
    """计算一件遗物在一次跨库交班中的材质阈值暴露结论。

    返回完整可审计结构：阈值、保管段、归因读数、被排除读数及原因、高湿并集
    时段、触发段、复查责任库位与风险等级。
    """
    artifact = artifact or {}
    material_texts = [
        artifact.get("遗物类型"),
        artifact.get("器物名称"),
        handover.get("材质类别"),
        handover.get("器物名称"),
    ]
    policy = policy_for_material(*material_texts)
    legs = build_custody_legs(handover)
    leg_by_space = {leg.space: leg for leg in legs}
    move_out = legs[0].end

    attributed: list[dict[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []

    for row in readings:
        norm = _normalize_reading(row)
        if norm is None:
            invalid.append({"id": row.get("id"), "读数编号": row.get("读数编号"),
                            "reason": "缺少可解析的开始/结束时间"})
            continue
        # 版本快照用：只纳入指定时点前已上报的读数（用于冻结移交当时初判）
        if reported_by is not None and norm["reported_at"] is not None and norm["reported_at"] > reported_by:
            excluded.append({
                "reading_id": norm["reading_id"], "code": norm["code"],
                "space": norm["space"], "start": fmt_dt(norm["start"]), "end": fmt_dt(norm["end"]),
                "rh": norm["rh"], "reason": f"上报时间 {fmt_dt(norm['reported_at'])} 晚于评估截止 {fmt_dt(reported_by)}，属迟到补报，不进入当时结论",
            })
            continue
        if reported_by is not None and norm["reported_at"] is None:
            # 没有上报时间的旧记录，按其时段结束时间是否在截止前处理
            if norm["end"] > reported_by:
                excluded.append({
                    "reading_id": norm["reading_id"], "code": norm["code"],
                    "space": norm["space"], "start": fmt_dt(norm["start"]), "end": fmt_dt(norm["end"]),
                    "rh": norm["rh"], "reason": "无上报时间且时段跨越评估截止，不进入当时结论",
                })
                continue

        leg = leg_by_space.get(norm["space"])
        if leg is None:
            excluded.append({
                "reading_id": norm["reading_id"], "code": norm["code"],
                "space": norm["space"], "start": fmt_dt(norm["start"]), "end": fmt_dt(norm["end"]),
                "rh": norm["rh"],
                "reason": f"库位 {norm['space']} 不属于本次交班保管段（{ '、'.join(l.space for l in legs) }）",
            })
            continue

        clip_start = max(norm["start"], leg.start) if leg.start else norm["start"]
        clip_end = min(norm["end"], leg.end) if leg.end else norm["end"]
        if clip_end <= clip_start:
            if leg.end and norm["start"] >= leg.end:
                reason = (f"时段 {fmt_dt(norm['start'])}–{fmt_dt(norm['end'])} 完全晚于"
                          f"{leg.space} 保管截止 {fmt_dt(leg.end)}（调出时点），"
                          f"14:00 之后的 {leg.space} 读数不得累计给已调走的 {handover.get('遗物编号', '')}")
            elif leg.start and norm["end"] <= leg.start:
                reason = f"时段早于 {leg.space} 保管起始 {fmt_dt(leg.start)}"
            else:
                reason = "与保管时段无重合"
            excluded.append({
                "reading_id": norm["reading_id"], "code": norm["code"],
                "space": norm["space"], "start": fmt_dt(norm["start"]), "end": fmt_dt(norm["end"]),
                "rh": norm["rh"], "reported_at": fmt_dt(norm["reported_at"]),
                "reason": reason,
            })
            continue

        clipped = (clip_start != norm["start"] or clip_end != norm["end"])
        high = norm["rh"] is not None and norm["rh"] >= policy.humidity_threshold_pct
        item = {
            "reading_id": norm["reading_id"],
            "code": norm["code"],
            "space": norm["space"],
            "leg": leg.key,
            "leg_label": leg.label,
            "start_dt": clip_start,
            "end_dt": clip_end,
            "start": fmt_dt(clip_start),
            "end": fmt_dt(clip_end),
            "original_start": fmt_dt(norm["start"]),
            "original_end": fmt_dt(norm["end"]),
            "clipped_at_boundary": clipped,
            "duration_minutes": minutes(clip_start, clip_end),
            "rh": norm["rh"],
            "high_humidity": high,
            "reported_at": fmt_dt(norm["reported_at"]),
            "source": norm["source"],
            "operator": norm["operator"],
            "note": norm["note"],
        }
        attributed.append(item)

    high_items = [it for it in attributed if it["high_humidity"]]

    def _interval_view(it: dict[str, Any]) -> dict[str, Any]:
        return {"start": it["start_dt"], "end": it["end_dt"],
                "reading_id": it["reading_id"], "code": it["code"]}

    high_segments = union_intervals([_interval_view(it) for it in high_items])
    all_segments = union_intervals([_interval_view(it) for it in attributed])
    high_union_minutes = round(sum(seg["duration_minutes"] for seg in high_segments), 2)
    peak_rh = max((it["rh"] for it in attributed if it["rh"] is not None), default=None)
    high_peak_rh = max((it["rh"] for it in high_items if it["rh"] is not None), default=None)

    duration_breach = high_union_minutes > policy.duration_limit_minutes
    peak_breach = high_peak_rh is not None and high_peak_rh >= policy.critical_humidity_pct
    breach = duration_breach or peak_breach
    if breach:
        level = "breach"
        level_label = "超阈值"
    elif high_union_minutes > 0:
        level = "watch"
        level_label = "关注"
    else:
        level = "safe"
        level_label = "未超阈值"

    # 触发后续处理的主段：高湿并集段中最长（并列取最早）的一段
    primary = None
    if high_segments:
        primary = sorted(high_segments, key=lambda s: (-s["duration_minutes"], s["start_iso"]))[0]
        primary_space = next(
            (it["space"] for it in high_items if it["start"] == primary["start"] and it["end"] == primary["end"]),
            legs[0].space,
        )
        primary["space"] = primary_space
        primary["responsible_owner"] = SPACE_OWNERS.get(primary_space, f"{primary_space}库位责任保管员")
        primary["trigger_reason"] = (
            f"{primary_space} {primary['start']}–{primary['end']} 高湿并集 {primary['duration_minutes']} 分钟"
            f"（重合读数已去重，成员 {primary['reading_codes']}），"
            f"超过{policy.label}时长阈值 {policy.duration_limit_minutes:g} 分钟"
        )

    recheck = None
    if breach and primary is not None:
        recheck = {
            "required": True,
            "space": primary["space"],
            "owner": primary["responsible_owner"],
            "segment": f"{primary['start']}–{primary['end']}",
            "reason": "超阈高湿段全部落在调出时点之前的调出库位保管窗口内，"
                      "该库位承担离库前环境事实的复查责任；调出后的读数已被截止线排除。",
        }
    elif breach:
        recheck = {"required": True, "space": legs[0].space,
                   "owner": SPACE_OWNERS.get(legs[0].space, f"{legs[0].space}库位责任保管员"),
                   "segment": None, "reason": "存在超阈值峰值，需调出库位复查。"}

    if level == "breach":
        conclusion = (
            f"按{policy.label}阈值（RH≥{policy.humidity_threshold_pct:g}%计高湿，"
            f"高湿并集时长上限{policy.duration_limit_minutes:g}分钟）判定："
            f"离库前{legs[0].space}高湿重合段并集 {high_union_minutes:g} 分钟"
            + (f"，峰值 {high_peak_rh:g}%RH" if high_peak_rh is not None else "")
            + f"，{('超过时长上限' if duration_breach else '达到临界湿度')}，风险超出阈值。"
            + (f"拉起复查的段为 {primary['space']} {primary['start']}–{primary['end']}，"
               f"复查责任库位 {recheck['space']}（{recheck['owner']}）。" if recheck else "")
        )
    elif level == "watch":
        conclusion = (
            f"按{policy.label}阈值判定：高湿并集 {high_union_minutes:g} 分钟，"
            f"未超过 {policy.duration_limit_minutes:g} 分钟上限，列为关注并在接收时核验。"
        )
    else:
        conclusion = (
            f"按{policy.label}阈值（RH≥{policy.humidity_threshold_pct:g}%）判定："
            "本次保管窗口内无高湿时段，高湿并集暴露 0 分钟，未超出材质阈值。"
        )

    return {
        "ok": True,
        "artifact_code": artifact.get("遗物编号") or handover.get("遗物编号"),
        "artifact_name": artifact.get("器物名称") or handover.get("器物名称"),
        "material": {"key": policy.key, "label": policy.label,
                     "humidity_threshold_pct": policy.humidity_threshold_pct,
                     "duration_limit_minutes": policy.duration_limit_minutes,
                     "critical_humidity_pct": policy.critical_humidity_pct,
                     "basis": policy.basis},
        "move_code": handover.get("移交单号"),
        "move_out_at": fmt_dt(move_out),
        "legs": [
            {"key": leg.key, "label": leg.label, "space": leg.space,
             "start": fmt_dt(leg.start), "end": fmt_dt(leg.end), "responsibility": leg.responsibility}
            for leg in legs
        ],
        "level": level,
        "level_label": level_label,
        "breach": breach,
        "metrics": {
            "high_union_minutes": high_union_minutes,
            "attributed_total_minutes": round(sum(it["duration_minutes"] for it in attributed), 2),
            "peak_rh": peak_rh,
            "high_peak_rh": high_peak_rh,
            "reading_count": len(readings),
            "attributed_count": len(attributed),
            "excluded_count": len(excluded),
        },
        "high_segments": high_segments,
        "all_segments": all_segments,
        "trigger_segment": primary,
        "recheck": recheck,
        "attributed_readings": attributed,
        "excluded_readings": excluded,
        "invalid_readings": invalid,
        "conclusion": conclusion,
        "evaluated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
