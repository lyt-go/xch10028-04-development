"""跨库移交单服务（MOVE-97）。

一条移交单记录一件实物从调出库位（A库）到修复室的跨库交班事实，以及修复室
对移交申请的领取与凭风险单接收。关键边界：

- ``领取申请`` 只是修复室把受理后的申请认领到具体修复师名下，**不转移实物
  保管责任**；接收前保管责任仍在调出库位 A 库。
- ``确认接收`` 必须关联修复移交风险单：修复师凭单接收。若实时判定超阈且
  风险单未闭环，接收仍可先行，但单子标记为“受限接收”，只允许受限操作，
  不可逆处理由 ``handover_risk.irreversible_gate`` 在修复服务处拦截。
- 接收签收后保管责任转移到修复室接收修复师，全过程写入 ``流转记录``。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.handover_risk import HandoverRiskService, now_text
from app.store import store


# 受限接收时允许先做的操作（可逆/非接触/保障性）
RESTRICTED_ALLOWED = [
    "接收核对与状态建档",
    "拍照/影像记录与病害留档",
    "非接触式检查与测量",
    "温湿度持续监测与库房/修复室环境调控（除湿、控湿）",
    "表面浮尘干除等可逆清洁",
]
# 受限期间禁止的不可逆处理（闸门按动作名拦截）
IRREVERSIBLE_ACTIONS = ["实施不可逆处理", "完成修复"]


class RepairHandoverService(BaseModuleService):
    MODULE = "repair_handover"
    ENTITY = "跨库移交单"
    LIST_FIELDS = [
        "移交单号", "遗物编号", "器物名称", "材质类别", "调出库位", "调入库位",
        "调出时间", "交班人", "接修部门", "受理人", "受理时间", "签名时间", "备注说明",
    ]
    REQUIRED_FIELDS = ["移交单号", "遗物编号", "调出库位", "调出时间"]
    STATUS_ORDER = ["申请已受理", "修复室已领取", "已接收", "已退回"]
    ACTION_RULES = {
        "领取申请": "修复室已领取",
        "确认接收": "已接收",
        "退回申请": "已退回",
    }
    NEGATIVE_ACTIONS = ["退回申请"]

    # ---------------------------------------------------------------- reads

    def get_by_code(self, move_code: str) -> dict[str, Any] | None:
        return next(
            (m for m in store.rows(self.MODULE)
             if str(m.get("移交单号", "")).casefold() == str(move_code).casefold()),
            None,
        )

    def get_by_artifact(self, artifact_code: str) -> dict[str, Any] | None:
        moves = [m for m in store.rows(self.MODULE)
                 if str(m.get("遗物编号", "")) == str(artifact_code)]
        return moves[-1] if moves else None

    def current_custody(self, move: dict[str, Any]) -> dict[str, Any]:
        return current_custody(move)

    def _risk_service(self) -> HandoverRiskService:
        from app.services import service_for
        svc = service_for("handover_risk")
        assert isinstance(svc, HandoverRiskService)
        return svc

    # ---------------------------------------------------------------- claim

    def claim(self, entry_id: int, operator: str | None = None,
              remark: str | None = None) -> dict[str, Any]:
        move = store.find(self.MODULE, entry_id)
        if move is None:
            return {"ok": False, "message": f"{self.ENTITY} {entry_id} 不存在"}
        if move.get("status") == "已退回":
            return {"ok": False, "message": f"移交单 {move.get('移交单号')} 已退回，不能领取"}
        if move.get("status") in ("修复室已领取", "已接收"):
            risk = self._risk_service().get_sheet_by_move(move["移交单号"])
            tail = "且已凭风险单接收" if move.get("status") == "已接收" else "等待凭风险单接收"
            return {"ok": True, "already": True, "handover": move, "risk_sheet": risk,
                    "message": f"移交单 {move['移交单号']} 申请已由 {move.get('领取人')} 领取（{tail}），无需重复领取"}

        actor = (operator or move.get("受理人") or "修复师（工作台）").strip()
        with store.edit(self.MODULE):
            current = store.find(self.MODULE, entry_id)
            current["status"] = "修复室已领取"
            current["pending"] = True
            current["领取人"] = actor
            current["领取时间"] = now_text()
            current.setdefault("流转记录", []).append({
                "time": current["领取时间"],
                "action": "修复室领取申请",
                "operator": actor,
                "detail": (f"修复室 {actor} 领取 {current.get('移交单号')} 移交申请；"
                           "领取为任务认领，实物保管责任在凭风险单接收签收前仍由调出库位承担。"
                           + (f" 备注：{remark}" if remark else "")),
            })
            move = current

        # 风险单办理记录（独立事务）
        risk = self._risk_service().get_sheet_by_move(move["移交单号"])
        if risk is not None:
            self._risk_service().append_handling(
                risk["id"], "修复室领取移交申请", actor,
                f"{actor} 已领取 MOVE 申请，准备凭 {risk['风险单号']} 接收 {move.get('遗物编号')}。",
            )

        return {"ok": True, "message": f"修复室已领取 {move['移交单号']} 申请（领取人：{actor}）；请凭修复移交风险单确认接收",
                "handover": move, "risk_sheet": risk}

    # -------------------------------------------------------------- reception

    def receive(self, entry_id: int, operator: str | None = None,
                remark: str | None = None, risk_sheet_id: int | None = None) -> dict[str, Any]:
        move = store.find(self.MODULE, entry_id)
        if move is None:
            return {"ok": False, "message": f"{self.ENTITY} {entry_id} 不存在"}
        if move.get("status") == "已退回":
            return {"ok": False, "message": f"移交单 {move.get('移交单号')} 已退回，不能接收"}

        risk_svc = self._risk_service()
        if move.get("status") == "已接收":
            sheet = risk_svc.get_sheet_by_move(move["移交单号"])
            evaluation = risk_svc.live_evaluation(sheet) if sheet else None
            return {
                "ok": True, "already_received": True,
                "message": f"移交单 {move['移交单号']} 已由 {move.get('接收人')} 于 {move.get('接收时间')} 凭风险单接收，无需重复办理",
                "handover": move, "risk_sheet": sheet, "evaluation": evaluation,
                "custody": current_custody(move), "restrictions": move.get("接收限制"),
            }

        if risk_sheet_id is not None:
            sheet = risk_svc.get_entry(int(risk_sheet_id))
            if sheet is None or str(sheet.get("关联移交单")) != str(move.get("移交单号")):
                return {"ok": False,
                        "message": "接收接口关联的风险单与本次跨库交班不一致，禁止接收"}
        else:
            sheet = risk_svc.get_sheet_by_move(move["移交单号"])
        if sheet is None:
            return {"ok": False,
                    "message": f"缺少修复移交风险单：{move.get('移交单号')} 必须关联风险单后，"
                               "修复师才能凭单接收待处理遗物，不能跳过风险判定"}

        evaluation = risk_svc.live_evaluation(sheet)
        actor = (operator or move.get("领取人") or move.get("受理人") or "修复师（工作台）").strip()
        restricted = bool(evaluation["breach"]) or sheet.get("风险等级") == "超阈值"
        custody = risk_svc.custody_view(move, sheet)
        restrictions = {
            "restricted_reception": restricted,
            "allowed_operations": RESTRICTED_ALLOWED,
            "blocked_operations": IRREVERSIBLE_ACTIONS if restricted else [],
            "gate_sheet": sheet.get("风险单号"),
            "recheck_owner": evaluation.get("recheck", {}).get("owner") if evaluation.get("recheck") else None,
            "rule": ("超阈风险单未闭环前可先接收并开展受限操作；"
                     "「实施不可逆处理/完成修复」由修复服务风险闸门拦截，"
                     "须先完成 A 库复查并闭环风险单。" if restricted
                     else "当前结论未超材质阈值，按常规接收；如后续补报推高风险，闸门仍会生效。"),
        }

        with store.edit(self.MODULE):
            current = store.find(self.MODULE, entry_id)
            current["status"] = "已接收"
            current["pending"] = False
            current["接收人"] = actor
            current["接收时间"] = now_text()
            current["风险单号"] = sheet.get("风险单号")
            current["风险等级"] = evaluation["level_label"]
            current["复查责任库位"] = (evaluation.get("recheck") or {}).get("space", sheet.get("复查责任库位", ""))
            current["受限接收"] = restricted
            current["接收限制"] = restrictions
            current["保管责任"] = {
                "接收前": custody["before_reception"],
                "接收后": {
                    "责任方": "修复室",
                    "责任人": actor,
                    "起始时间": current["接收时间"],
                    "依据": f"修复师凭风险单 {sheet.get('风险单号')} 签收，保管责任自接收时转移至修复室。",
                },
            }
            current.setdefault("流转记录", []).append({
                "time": current["接收时间"],
                "action": "凭风险单接收" + ("（受限）" if restricted else ""),
                "operator": actor,
                "detail": (
                    f"关联风险单 {sheet.get('风险单号')} 与实物 {move.get('遗物编号')}、"
                    f"交班单 {move.get('移交单号')}；实时判定 {evaluation['level_label']}"
                    f"（高湿并集 {evaluation['metrics']['high_union_minutes']} 分钟）。"
                    + ("本次为先接收、受限操作：" + restrictions["rule"] if restricted else "常规接收。")
                    + (f" 备注：{remark}" if remark else "")
                ),
            })
            move = current

        # 风险单侧登记接收（独立事务）
        updated_sheet = risk_svc.append_handling(
            sheet["id"],
            "修复师凭单接收" + ("（受限接收）" if restricted else ""),
            actor,
            f"接收 {move.get('遗物编号')}（{move.get('器物名称')}）于 {move['接收时间']}；"
            f"接收后保管责任转移至修复室 {actor}。"
            + (f" 当前超阈段由 {restrictions['recheck_owner']} 承担复查；仅允许受限操作。" if restricted else ""),
        )
        with store.edit(risk_svc.MODULE):
            sh = store.find(risk_svc.MODULE, sheet["id"])
            if sh is not None:
                sh["接收状态"] = "已接收（受限）" if restricted else "已接收（正常）"
                sh["接收人"] = actor
                sh["接收时间"] = move["接收时间"]
                updated_sheet = sh

        return {
            "ok": True,
            "message": (
                f"已凭风险单 {sheet['风险单号']} 接收 {move['移交单号']} 的 {move.get('遗物编号')}："
                + ("风险超阈，本次按「先接收 + 受限操作」办理，不可逆处理暂被闸门拦截。"
                   if restricted else "风险未超阈值，按常规接收。")
            ),
            "handover": move,
            "risk_sheet": updated_sheet,
            "evaluation": evaluation,
            "custody": current_custody(move),
            "restrictions": restrictions,
        }

    def reject(self, entry_id: int, operator: str | None = None,
               remark: str | None = None) -> dict[str, Any]:
        move = store.find(self.MODULE, entry_id)
        if move is None:
            return {"ok": False, "message": f"{self.ENTITY} {entry_id} 不存在"}
        actor = operator or "修复室"
        with store.edit(self.MODULE):
            current = store.find(self.MODULE, entry_id)
            current["status"] = "已退回"
            current["pending"] = False
            current["abnormal"] = True
            current.setdefault("流转记录", []).append({
                "time": now_text(), "action": "退回申请", "operator": actor,
                "detail": remark or "修复室退回该移交申请",
            })
            move = current
        return {"ok": True, "message": f"移交单 {move['移交单号']} 已退回", "handover": move}

    # ------------------------------------------------------- generic actions

    def run_action(self, entry_id: int, action: str, remark: str | None = None,
                   operator: str | None = None) -> tuple[dict[str, Any] | None, str]:
        if action == "领取申请":
            result = self.claim(entry_id, operator=operator, remark=remark)
            return (result.get("handover"), result["message"]) if result["ok"] else (None, result["message"])
        if action == "确认接收":
            result = self.receive(entry_id, operator=operator, remark=remark)
            return (result.get("handover"), result["message"]) if result["ok"] else (None, result["message"])
        if action == "退回申请":
            result = self.reject(entry_id, operator=operator, remark=remark)
            return (result.get("handover"), result["message"]) if result["ok"] else (None, result["message"])
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"


def current_custody(move: dict[str, Any]) -> dict[str, Any]:
    """供查询接口使用的当前保管责任视图。"""
    record = move.get("保管责任") or {}
    if move.get("status") == "已接收":
        return {
            "状态": "已接收，保管责任在修复室",
            "接收前": record.get("接收前"),
            "当前责任方": (record.get("接收后") or {}).get("责任方", "修复室"),
            "当前责任人": move.get("接收人"),
            "接收时间": move.get("接收时间"),
        }
    return {
        "状态": "未完成接收签收，保管责任仍在调出库位",
        "接收前": record.get("接收前") or {
            "责任方": f"{move.get('调出库位', 'A库')}（调出库位/库房）",
            "责任人": move.get("交班人", ""),
            "依据": f"调出时间 {move.get('调出时间')} 已签名；领取申请不转移实物保管责任。",
        },
        "当前责任方": move.get("调出库位", "A库"),
        "当前责任人": move.get("交班人", ""),
        "接收时间": None,
    }
