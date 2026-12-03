"""修复移交风险专用接口：风险单核查、重新判定、库位复查、闭环、接收与暴露查询。

路由在通用资源路由（``/api/{module}``）之前注册，固定路径优先匹配；
业务判断全部在 ``app/services`` 中，本层只做参数接收与结果包装。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services import service_for

router = APIRouter(prefix="/api", tags=["修复移交风险"])


class OperatorBody(BaseModel):
    operator: str | None = None
    remark: str | None = None


class ReceiveBody(BaseModel):
    operator: str | None = None
    remark: str | None = None
    risk_sheet_id: int | None = None


class RecheckBody(BaseModel):
    operator: str | None = None
    conclusion: str = ""
    remark: str | None = None


def _risk_service():
    svc = service_for("handover_risk")
    if svc is None:
        raise HTTPException(status_code=500, detail="风险单服务未注册")
    return svc


def _handover_service():
    svc = service_for("repair_handover")
    if svc is None:
        raise HTTPException(status_code=500, detail="跨库移交服务未注册")
    return svc


# ---------------------------------------------------------------- risk sheets

@router.get("/risk-sheet/{sheet_id}")
def get_risk_sheet(sheet_id: int) -> dict[str, Any]:
    result = _risk_service().detail(sheet_id)
    if result is None:
        raise HTTPException(status_code=404, detail=f"修复移交风险单 {sheet_id} 不存在")
    return result


@router.get("/risk-sheet/by-move/{move_code}")
def get_risk_sheet_by_move(move_code: str) -> dict[str, Any]:
    svc = _risk_service()
    sheet = svc.get_sheet_by_move(move_code)
    if sheet is None:
        raise HTTPException(status_code=404, detail=f"未找到移交单 {move_code} 对应的修复移交风险单")
    return svc.detail(sheet["id"])


@router.get("/risk-sheet/by-artifact/{artifact_code}")
def get_risk_sheet_by_artifact(artifact_code: str) -> dict[str, Any]:
    svc = _risk_service()
    sheet = svc.get_sheet_by_artifact(artifact_code)
    if sheet is None:
        raise HTTPException(status_code=404, detail=f"遗物 {artifact_code} 没有修复移交风险单")
    return svc.detail(sheet["id"])


@router.post("/risk-sheet/{sheet_id}/reassess")
def reassess_risk_sheet(sheet_id: int, body: OperatorBody) -> dict[str, Any]:
    result = _risk_service().reassess(sheet_id, operator=body.operator, remark=body.remark)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("message", "风险重新判定失败"))
    return result


@router.post("/risk-sheet/{sheet_id}/recheck")
def register_recheck(sheet_id: int, body: RecheckBody) -> dict[str, Any]:
    result = _risk_service().register_recheck(
        sheet_id, operator=body.operator, conclusion=body.conclusion, remark=body.remark)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("message", "库位复查登记失败"))
    return result


@router.post("/risk-sheet/{sheet_id}/close")
def close_risk_sheet(sheet_id: int, body: OperatorBody) -> dict[str, Any]:
    result = _risk_service().close_sheet(sheet_id, operator=body.operator, remark=body.remark)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("message", "风险单闭环失败"))
    return result


# ---------------------------------------------------------------- handovers

@router.get("/handovers/by-code/{move_code}")
def get_handover_by_code(move_code: str) -> dict[str, Any]:
    svc = _handover_service()
    move = svc.get_by_code(move_code)
    if move is None:
        raise HTTPException(status_code=404, detail=f"跨库移交单 {move_code} 不存在")
    risk_svc = _risk_service()
    sheet = risk_svc.get_sheet_by_move(move_code)
    return {
        "ok": True,
        "handover": move,
        "risk_sheet": risk_svc.detail(sheet["id"]) if sheet else None,
        "custody": svc.current_custody(move) if hasattr(svc, "current_custody") else None,
    }


@router.post("/handover/{move_id}/claim")
def claim_handover(move_id: int, body: OperatorBody) -> dict[str, Any]:
    result = _handover_service().claim(move_id, operator=body.operator, remark=body.remark)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("message", "领取失败"))
    return result


@router.post("/handover/{move_id}/receive")
def receive_handover(move_id: int, body: ReceiveBody) -> dict[str, Any]:
    """修复接收接口：把风险单关联到实物与本次跨库交班，办理凭单接收。"""
    result = _handover_service().receive(
        move_id,
        operator=body.operator,
        remark=body.remark,
        risk_sheet_id=body.risk_sheet_id,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("message", "接收失败"))
    return result


# ------------------------------------------------------------- exposure query

@router.get("/artifact-exposure/{artifact_code}")
def artifact_exposure(artifact_code: str, move_code: str | None = None) -> dict[str, Any]:
    """按实物聚合的温湿度暴露判定：截止线、区间并集去重、材质阈值与复查库位。"""
    handover_svc = _handover_service()
    risk_svc = _risk_service()
    if move_code:
        move = handover_svc.get_by_code(move_code)
    else:
        move = handover_svc.get_by_artifact(artifact_code)
    if move is None:
        raise HTTPException(status_code=404,
                            detail=f"遗物 {artifact_code} 没有跨库交班记录，无法按保管段判定暴露")
    sheet = risk_svc.get_sheet_by_move(move.get("移交单号", ""))
    evaluation = risk_svc.live_evaluation(sheet) if sheet else _evaluate_without_sheet(move)
    return {
        "ok": True,
        "artifact_code": artifact_code,
        "handover": move,
        "risk_sheet_id": sheet["id"] if sheet else None,
        "evaluation": evaluation,
        "custody": handover_svc.current_custody(move),
        "gate": risk_svc.irreversible_gate(artifact_code),
    }


def _evaluate_without_sheet(move: dict[str, Any]) -> dict[str, Any]:
    from app.services.exposure import evaluate_exposure
    from app.store import store
    artifact = next(
        (a for a in store.rows("artifact_register")
         if str(a.get("遗物编号", "")) == str(move.get("遗物编号", ""))),
        None,
    )
    return evaluate_exposure(artifact=artifact, handover=move, readings=store.rows("env_exposure"))
