"""统一资源接口：查询、导出、登记和动作按模块 key 分派到领域服务。"""
from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.schemas import ActionPayload, ActionResult, EntryPayload, PageResult
from app.services import service_for

router = APIRouter(prefix="/api", tags=["业务资源"])


def require_service(module: str):
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    return service


@router.get("/{module}", response_model=PageResult[dict])
def list_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> PageResult[dict]:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, total = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=page, size=size)
    return PageResult(items=items, total=total, page=page, size=size)


@router.get("/{module}/export")
def export_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = require_service(module)
    filters = {
        key: value.strip()
        for key, value in request.query_params.items()
        if key in service.LIST_FIELDS and value.strip()
    }
    items, _ = service.list_entries(
        filters=filters, keyword=keyword, status=status, page=1, size=1_000_000)
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", *service.LIST_FIELDS, "status"])
    for item in items:
        values = [item.get("id"), *(item.get(field, "") for field in service.LIST_FIELDS),
                  item.get("status", "")]
        writer.writerow([
            "'" + str(value) if str(value or "").startswith(("=", "+", "-", "@")) else value
            for value in values
        ])
    return StreamingResponse(
        iter([output.getvalue()]), media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{module}.csv"'},
    )


@router.get("/_cross/snapshot")
def cross_module_snapshot() -> dict[str, object]:
    """跨模块联动快照：返回所有模块间联动的当前状态。"""
    from app.services.cross_module import cross_module_snapshot as get_snapshot
    return get_snapshot()


@router.post("/_cross/dataflow")
def execute_data_flow(payload: ActionPayload) -> dict[str, object]:
    """执行跨模块数据流编排。payload.action 为数据流名称，payload.remark 为参数。"""
    from app.services.data_flow import execute_flow
    result = execute_flow(payload.action, payload.remark)
    return {"ok": True, "flow": payload.action, "result": result}

@router.get("/team_checkin/qualification")
def checkin_qualification(
    event: str = Query(default=""),
    team_name: str = Query(default=""),
    entry_id: int | None = Query(default=None),
) -> dict[str, Any]:
    """报到单资格核对：用本队同一赛事的报名资格结果决定能否确认这张单。"""
    from app.services.qualification import evaluate_checkin_qualification, qualification_for

    if entry_id is not None:
        service = require_service("team_checkin")
        checkin = service.get_entry(entry_id)
        if checkin is None:
            return {"ok": False, "qualified": False, "message": f"报到单 {entry_id} 不存在或已归档"}
        decision = evaluate_checkin_qualification(checkin)
    else:
        decision = qualification_for(team_name, event)
    return {"ok": True, **decision}


@router.get("/team_registration/qualification")
def registration_qualification(
    event: str = Query(default=""),
    team_name: str = Query(default=""),
    order_id: int | None = Query(default=None),
) -> dict[str, Any]:
    """注册资格查询：只读，不审核、不确认报到、不登记跳过回执。"""
    from app.services import team_registration

    order = team_registration.find_order(order_id) if order_id is not None else None
    if order is None and event and team_name:
        order = team_registration.find_open_order(event, team_name)
        if order is None:
            order = team_registration.latest_order_raw(event, team_name)
    open_order = team_registration.find_open_order(event, team_name) if event and team_name else None
    if order is None:
        return {
            "ok": False,
            "message": "未找到对应的注册单，请先登记注册单或给出赛事和队伍",
            "event": event,
            "team_name": team_name,
            "order_id": None,
            "pending_team_ids": [],
            "passed_team_ids": [],
            "can_continue_current": False,
            "need_new_order": False,
            "skip_receipt": None,
        }
    preview = team_registration.qualification_preview(order)
    if open_order is not None:
        # 资格查询看到的是当期可继续的注册单，不能让旧单的跳过回执误导值班员。
        preview["continuing_order_id"] = open_order.get("id")
        preview["can_continue_current"] = True
        preview["need_new_order"] = False
        if not preview.get("skip_receipt"):
            preview["skip_receipt"] = None
    return {"ok": True, **preview}


@router.post("/team_registration/{order_id}/supplement")
def supplement_registration(
    order_id: int,
    payload: EntryPayload,
) -> ActionResult:
    """补交报名：必须同一赛事、同一队伍；同一请求号幂等。"""
    from app.services import team_registration

    view, message, _replayed = team_registration.supplement_order(
        order_id, payload.values, payload.remark)
    return ActionResult(ok=view is not None, message=message, entry=view)


@router.get("/team_registration/lookup")
def lookup_registration(
    event: str = Query(default=""),
    team_name: str = Query(default=""),
    request_id: str = Query(default=""),
) -> dict[str, Any]:
    """值班员核对：这笔补录还能不能在当次继续，还是已记跳过回执需另开办理。"""
    from app.services import team_registration

    orders = team_registration.lookup_orders(
        event=event, team_name=team_name, request_id=request_id)
    latest = orders[-1] if orders else None
    return {
        "ok": True,
        "orders": orders,
        "total": len(orders),
        "latest": latest,
        "can_continue_current": bool(latest and latest.get("can_continue_current")),
        "need_new_order": bool(latest and latest.get("need_new_order")),
    }


@router.get("/{module}/{entry_id}", response_model=dict)
def get_entry(module: str, entry_id: int) -> dict[str, Any]:
    service = require_service(module)
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY} {entry_id} 不存在或已归档")
    return entry


@router.post("/{module}", response_model=ActionResult)
def create_entry(module: str, payload: EntryPayload) -> ActionResult:
    service = require_service(module)
    entry, missing = service.create_entry(payload.values)
    if missing:
        return ActionResult(ok=False, message=f"缺少必填字段：{'、'.join(missing)}")
    return ActionResult(ok=True, message=f"{service.ENTITY}已登记", entry=entry)


@router.post("/{module}/{entry_id}/actions", response_model=ActionResult)
def run_action(module: str, entry_id: int, payload: ActionPayload) -> ActionResult:
    action = payload.action.strip()
    if module == "team_registration":
        from app.services import team_registration

        if action == "补交报名":
            view, message, _replayed = team_registration.supplement_order(
                entry_id, {}, payload.remark)
            return ActionResult(ok=view is not None, message=message, entry=view)
    service = require_service(module)
    entry, message = service.run_action(entry_id, action)
    return ActionResult(ok=entry is not None, message=message, entry=entry)
