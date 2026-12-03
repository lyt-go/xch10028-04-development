"""修复移交风险单服务。

风险单把三件事绑在一起：**实物**（artifact_register 中的 ARTI-0971）、
**这次跨库交班**（repair_handover 中的 MOVE-97）、以及**按材质计算的暴露
结论**（exposure 引擎读取 env_exposure 时段读数）。

不可变与可追溯约定：
- 原读数行与 MOVE-97 当时 14:00 签过的移交事实永不被本服务改写；
- 风险结论以 ``结论版本`` 追加留存：移交初判 v1 冻结，迟到补报后的重判
  生成 v2……新旧结论都可在 ``办理记录`` / ``结论版本`` 中区分；
- 超阈时查询直接给出承担复查的库位（触发段所在调出库位 A 库及其责任人）；
- 风险单未闭环前，修复师对该遗物办理不可逆处理会被闸门拦截，不能跳过该单。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services.exposure import evaluate_exposure
from app.store import store


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


class HandoverRiskService(BaseModuleService):
    MODULE = "handover_risk"
    ENTITY = "修复移交风险单"
    LIST_FIELDS = [
        "风险单号", "关联遗物", "关联移交单", "器物名称", "材质类别",
        "材质阈值", "风险等级", "当前结论", "复查责任库位", "复查承担人",
        "复查状态", "接收状态", "处置状态", "风险单状态", "开单时间", "风险负责人", "备注说明",
    ]
    REQUIRED_FIELDS = ["风险单号", "关联遗物", "关联移交单"]
    STATUS_ORDER = ["风险初判", "超阈值待复查", "复查中", "复查完成待确认", "已闭环"]
    ACTION_RULES = {
        "刷新判定": "超阈值待复查",
        "登记复查": "复查完成待确认",
        "闭环放行": "已闭环",
    }
    NEGATIVE_ACTIONS = []

    # ------------------------------------------------------------------ reads

    def get_sheet_by_move(self, move_code: str) -> dict[str, Any] | None:
        return next(
            (s for s in store.rows(self.MODULE)
             if str(s.get("关联移交单", "")).casefold() == str(move_code).casefold()),
            None,
        )

    def get_sheet_by_artifact(self, artifact_code: str) -> dict[str, Any] | None:
        sheets = [
            s for s in store.rows(self.MODULE)
            if str(s.get("关联遗物", "")).casefold() == str(artifact_code).casefold()
        ]
        if not sheets:
            return None
        return max(sheets, key=lambda s: int(s.get("id", 0)))

    def linked_move(self, sheet: dict[str, Any]) -> dict[str, Any] | None:
        return next(
            (m for m in store.rows("repair_handover")
             if str(m.get("移交单号", "")) == str(sheet.get("关联移交单", ""))),
            None,
        )

    def linked_artifact(self, sheet: dict[str, Any]) -> dict[str, Any] | None:
        return next(
            (a for a in store.rows("artifact_register")
             if str(a.get("遗物编号", "")) == str(sheet.get("关联遗物", ""))),
            None,
        )

    def live_evaluation(self, sheet: dict[str, Any]) -> dict[str, Any]:
        """用当前全部读数实时计算该单的暴露结论（不写库）。"""
        move = self.linked_move(sheet) or {
            "移交单号": sheet.get("关联移交单"),
            "遗物编号": sheet.get("关联遗物"),
            "材质类别": sheet.get("材质类别"),
            "调出时间": sheet.get("调出时间"),
            "调出库位": sheet.get("复查责任库位"),
        }
        artifact = self.linked_artifact(sheet) or {
            "遗物编号": sheet.get("关联遗物"),
            "器物名称": sheet.get("器物名称"),
            "遗物类型": sheet.get("材质类别"),
        }
        return evaluate_exposure(
            artifact=artifact,
            handover=move,
            readings=store.rows("env_exposure"),
        )

    def detail(self, sheet_id: int) -> dict[str, Any] | None:
        sheet = store.find(self.MODULE, sheet_id)
        if sheet is None:
            return None
        evaluation = self.live_evaluation(sheet)
        move = self.linked_move(sheet)
        gate = self.irreversible_gate(sheet.get("关联遗物", ""))
        return {
            "ok": True,
            "sheet": sheet,
            "evaluation": evaluation,
            "handover": move,
            "gate": gate,
            "custody": self.custody_view(move, sheet),
        }

    def custody_view(self, move: dict[str, Any] | None, sheet: dict[str, Any] | None = None) -> dict[str, Any]:
        """接收前后保管责任对照。领取申请不转移实物保管责任，凭单签收才转移。"""
        move = move or {}
        received = move.get("status") == "已接收"
        return {
            "received": received,
            "before_reception": {
                "责任方": f"{move.get('调出库位', 'A库')}（调出库位/库房）",
                "责任人": move.get("交班人", "保管员M"),
                "依据": f"MOVE-97 于 {move.get('调出时间', '2026-12-03 14:00')} 调出并签名；"
                        "修复室领取申请只意味着任务归属修复室，凭风险单签收前保管责任不转移。",
            },
            "after_reception": (
                {
                    "责任方": "修复室",
                    "责任人": move.get("接收人", ""),
                    "起始时间": move.get("接收时间", ""),
                    "依据": f"修复师凭风险单 { (sheet or {}).get('风险单号', move.get('风险单号', '')) } 完成接收签收，"
                            "保管责任转移至接收修复师；超阈时段仍受受限操作约束。",
                }
                if received else None
            ),
        }

    # ------------------------------------------------------------- versioning

    @staticmethod
    def _version_from_evaluation(evaluation: dict[str, Any], version: int, kind: str,
                                 operator: str, remark: str | None) -> dict[str, Any]:
        return {
            "version": version,
            "kind": kind,
            "evaluated_at": now_text(),
            "operator": operator,
            "remark": remark or "",
            "level": evaluation["level"],
            "level_label": evaluation["level_label"],
            "conclusion": evaluation["conclusion"],
            "material": evaluation["material"],
            "metrics": evaluation["metrics"],
            "high_segments": evaluation["high_segments"],
            "trigger_segment": evaluation["trigger_segment"],
            "recheck": evaluation["recheck"],
            "attributed_reading_ids": [it["reading_id"] for it in evaluation["attributed_readings"]],
            "excluded_readings": evaluation["excluded_readings"],
        }

    def append_handling(self, sheet_id: int, event: str, operator: str, detail: str) -> dict[str, Any] | None:
        """向风险单追加一条办理记录（跨模块动作的副作用，独立事务提交）。"""
        with store.edit(self.MODULE):
            sheet = store.find(self.MODULE, sheet_id)
            if sheet is None:
                return None
            sheet.setdefault("办理记录", []).append({
                "time": now_text(), "event": event, "operator": operator or "", "detail": detail,
            })
            return sheet

    def reassess(self, sheet_id: int, operator: str | None = None,
                 remark: str | None = None, kind: str = "迟到补报后重新判定") -> dict[str, Any]:
        sheet = store.find(self.MODULE, sheet_id)
        if sheet is None:
            return {"ok": False, "message": f"{self.ENTITY} {sheet_id} 不存在"}
        actor = (operator or "系统判定").strip()
        evaluation = self.live_evaluation(sheet)

        with store.edit(self.MODULE):
            current = store.find(self.MODULE, sheet_id)
            versions = current.setdefault("结论版本", [])
            next_version = max((int(v.get("version", 0)) for v in versions), default=0) + 1
            version = self._version_from_evaluation(evaluation, next_version, kind, actor, remark)
            versions.append(version)

            current["风险等级"] = evaluation["level_label"]
            current["当前结论"] = evaluation["conclusion"]
            current["材质阈值"] = (
                f"RH≥{evaluation['material']['humidity_threshold_pct']:g}%计高湿；"
                f"高湿并集时长>{evaluation['material']['duration_limit_minutes']:g}分钟判超阈；"
                f"峰值≥{evaluation['material']['critical_humidity_pct']:g}%RH临界"
            )
            trigger = evaluation.get("trigger_segment")
            recheck = evaluation.get("recheck")
            if evaluation["breach"] and recheck:
                current["复查责任库位"] = recheck["space"]
                current["复查承担人"] = recheck["owner"]
                current["复查状态"] = "待库位复查"
                current["风险单状态"] = "超阈值待复查"
                current["status"] = "超阈值待复查"
                current["abnormal"] = True
                current["pending"] = True
                current["复查任务"] = {
                    "状态": "待复查",
                    "责任库位": recheck["space"],
                    "责任人": recheck["owner"],
                    "触发时段": f"{trigger['start']}–{trigger['end']}" if trigger else "",
                    "触发段并集分钟": trigger["duration_minutes"] if trigger else None,
                    "发起时间": now_text(),
                }
            elif evaluation["level"] == "watch":
                current["复查状态"] = "关注待核"
                current["风险单状态"] = "结论关注"
                current["status"] = "风险初判"
                current["abnormal"] = False
            else:
                current["复查状态"] = "无需复查"
                current["风险单状态"] = "初判未超阈"
                current["status"] = "风险初判"
                current["abnormal"] = False

            current.setdefault("办理记录", []).append({
                "time": now_text(),
                "event": f"风险重新判定（v{next_version}·{evaluation['level_label']}）",
                "operator": actor,
                "detail": (
                    f"纳入全部 {evaluation['metrics']['reading_count']} 条读数实时计算："
                    f"高湿并集 {evaluation['metrics']['high_union_minutes']} 分钟，"
                    f"排除 {evaluation['metrics']['excluded_count']} 条（截止线/库位不符）。"
                    + (f"拉起处理段：{trigger['space']} {trigger['start']}–{trigger['end']}；"
                       f"复查责任库位 {recheck['space']}。" if recheck else "")
                    + (f" 备注：{remark}" if remark else "")
                ),
            })
            sheet = current

        # 同步摘要到交班单（独立事务，避免跨模块写锁）
        move = self.linked_move(sheet)
        if move is not None:
            self._sync_move_summary(move["id"], sheet)

        return {"ok": True, "message": f"风险单 {sheet['风险单号']} 已完成第 {next_version} 版判定：{evaluation['level_label']}",
                "sheet": sheet, "evaluation": evaluation}

    def _sync_move_summary(self, move_id: int, sheet: dict[str, Any]) -> None:
        with store.edit("repair_handover"):
            move = store.find("repair_handover", move_id)
            if move is None:
                return
            move["风险单号"] = sheet.get("风险单号")
            move["风险等级"] = sheet.get("风险等级")
            move["复查责任库位"] = sheet.get("复查责任库位")
            move["复查状态"] = sheet.get("复查状态")

    # ------------------------------------------------------------- recheck/close

    def register_recheck(self, sheet_id: int, operator: str | None = None,
                         conclusion: str = "", remark: str | None = None) -> dict[str, Any]:
        sheet = store.find(self.MODULE, sheet_id)
        if sheet is None:
            return {"ok": False, "message": f"{self.ENTITY} {sheet_id} 不存在"}
        if sheet.get("复查状态") == "复查完成":
            return {"ok": True, "already": True, "sheet": sheet,
                    "message": f"风险单 {sheet.get('风险单号')} 的 A 库复查已于 {sheet.get('复查完成时间')} 登记，无需重复"}
        actor = (operator or sheet.get("复查承担人") or "A库库位责任人").strip()
        evaluation = self.live_evaluation(sheet)
        if not (evaluation["breach"] or sheet.get("复查状态") in ("待库位复查", "复查中")):
            return {"ok": False, "message": "当前没有超出材质阈值的时段，无需发起库位复查"}
        text = (conclusion or remark or "").strip()
        if not text:
            return {"ok": False, "message": "请填写 A 库复查结论（核实高湿时段、处置措施与读数校准情况）"}

        with store.edit(self.MODULE):
            current = store.find(self.MODULE, sheet_id)
            current["复查状态"] = "复查完成"
            current["复查结论"] = text
            current["复查人"] = actor
            current["复查完成时间"] = now_text()
            current["风险单状态"] = "复查完成待确认"
            current["status"] = "复查完成待确认"
            task = current.setdefault("复查任务", {})
            task.update({"状态": "复查完成", "复查结论": text, "复查人": actor,
                         "完成时间": current["复查完成时间"]})
            current.setdefault("办理记录", []).append({
                "time": now_text(), "event": "调出库位复查完成", "operator": actor,
                "detail": f"复查责任库位 {current.get('复查责任库位')} 登记复查结论：{text}。"
                          "复查只核实事实与处置，不修改原读数、不改写历史风险结论版本。",
            })
            sheet = current
        return {"ok": True, "message": f"A库复查已登记，风险单 {sheet['风险单号']} 待修复方确认闭环", "sheet": sheet}

    def close_sheet(self, sheet_id: int, operator: str | None = None,
                    remark: str | None = None) -> dict[str, Any]:
        sheet = store.find(self.MODULE, sheet_id)
        if sheet is None:
            return {"ok": False, "message": f"{self.ENTITY} {sheet_id} 不存在"}
        if sheet.get("status") == "已闭环" or sheet.get("处置状态") == "已闭环":
            return {"ok": True, "already": True, "sheet": sheet,
                    "message": f"风险单 {sheet.get('风险单号')} 已于 {sheet.get('闭环时间')} 闭环，闸门保持解除"}
        actor = (operator or sheet.get("风险负责人") or "修复师").strip()
        evaluation = self.live_evaluation(sheet)
        if evaluation["breach"] and sheet.get("复查状态") != "复查完成":
            return {"ok": False,
                    "message": f"风险单 {sheet.get('风险单号')} 仍为超阈待复查（责任库位 "
                               f"{sheet.get('复查责任库位') or evaluation.get('recheck', {}).get('space')}），"
                               "A库复查未完成，不能闭环放行不可逆处理"}
        with store.edit(self.MODULE):
            current = store.find(self.MODULE, sheet_id)
            current["处置状态"] = "已闭环"
            current["风险单状态"] = "已闭环"
            current["status"] = "已闭环"
            current["闭环确认人"] = actor
            current["闭环时间"] = now_text()
            current["pending"] = False
            current.setdefault("办理记录", []).append({
                "time": now_text(), "event": "风险闭环放行", "operator": actor,
                "detail": f"修复方核对库位复查结论与受限处置方案后闭环风险单；"
                          f"历史结论版本 v1…v{len(current.get('结论版本', []))} 保持可查。"
                          + (f" 说明：{remark}" if remark else ""),
            })
            sheet = current
        return {"ok": True, "message": f"风险单 {sheet['风险单号']} 已闭环，不可逆处理闸门解除", "sheet": sheet}

    # ------------------------------------------------------------------ gate

    def irreversible_gate(self, artifact_code: str) -> dict[str, Any]:
        """修复师办理不可逆处理前的风险单闸门。

        无风险单（非本流程遗物）不拦截；有单但最新结论超阈且未闭环则拦截，
        并返回应承担复查的库位与可执行的解除路径。
        """
        sheet = self.get_sheet_by_artifact(str(artifact_code))
        if sheet is None:
            return {"blocked": False, "reason": "no_risk_sheet", "sheet": None}
        evaluation = self.live_evaluation(sheet)
        breach = sheet.get("风险等级") == "超阈值" or evaluation["level"] == "breach"
        closed = sheet.get("status") == "已闭环" or sheet.get("处置状态") == "已闭环"
        if breach and not closed:
            recheck = evaluation.get("recheck") or {}
            segment = evaluation.get("trigger_segment") or {}
            message = (
                f"不可逆处理不得跳过修复移交风险单 {sheet.get('风险单号')}："
                f"遗物 {artifact_code}（{sheet.get('器物名称', '')}）关联 {sheet.get('关联移交单')}，"
                f"按{evaluation['material']['label']}阈值，离库前 "
                f"{segment.get('space', recheck.get('space', 'A库'))} "
                f"{segment.get('start', '?')}–{segment.get('end', '?')} 高湿重合段并集 "
                f"{evaluation['metrics']['high_union_minutes']:g} 分钟"
                f"（阈值 {evaluation['material']['duration_limit_minutes']:g} 分钟）已超出阈值；"
                f"复查由 {recheck.get('space', sheet.get('复查责任库位', 'A库'))} "
                f"承担（{recheck.get('owner', sheet.get('复查承担人', '库位责任人'))}）。"
                "请先完成库位复查登记并由修复方闭环风险单，再办理不可逆处理；"
                "当前仅可进行建档、影像记录、非接触检测、环境调控等受限操作。"
            )
            return {"blocked": True, "reason": "risk_sheet_open_breach", "sheet": sheet,
                    "evaluation": evaluation, "message": message}
        return {"blocked": False, "reason": "closed_or_safe", "sheet": sheet, "evaluation": evaluation}

    # ------------------------------------------------------- generic actions

    def run_action(self, entry_id: int, action: str, remark: str | None = None,
                   operator: str | None = None) -> tuple[dict[str, Any] | None, str]:
        if action == "刷新判定":
            result = self.reassess(entry_id, operator=operator, remark=remark)
            return (result.get("sheet"), result["message"]) if result["ok"] else (None, result["message"])
        if action == "登记复查":
            result = self.register_recheck(entry_id, operator=operator, conclusion=remark or "")
            return (result.get("sheet"), result["message"]) if result["ok"] else (None, result["message"])
        if action == "闭环放行":
            result = self.close_sheet(entry_id, operator=operator, remark=remark)
            return (result.get("sheet"), result["message"]) if result["ok"] else (None, result["message"])
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
