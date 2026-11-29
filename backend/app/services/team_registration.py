"""队伍注册办理：注册单、审核入口、补交报名和跳过回执。

设计要点：
  - 注册单按「赛事 + 队伍」办理，审核、报到都只认同一赛事下的同一队伍；
  - 当次没有可供审核的报名资格时，登记跳过回执并明确说明原因，
    绝不顺手确认其他队伍的报到单；
  - 补交报名使用请求号做幂等：同一请求重复补录不会与空查询结果冲突；
  - 跳过回执一旦登记，补录不能塞回原注册单，只能另开办理；
  - 每次办理都会留下运行记录，重试时可以核对当次跳过的原因和已审核对象。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.store import store
from app.services.base import BaseModuleService
from app.services.qualification import (
    PENDING,
    QUALIFIED,
    find_passed_qualifications,
    find_pending_qualifications,
    normalize,
    team_status,
)

ORDER_MODULE = "team_registration"
OPEN_STATUSES = {"待办理", "办理中", "已审核待报到"}
SKIP_REASON = "当次未找到同一赛事、同一队伍的待审核报名资格"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _orders() -> list[dict[str, Any]]:
    return store.rows(ORDER_MODULE)


def find_order(order_id: int) -> dict[str, Any] | None:
    for order in _orders():
        if int(order.get("id", 0)) == int(order_id):
            return order
    return None


def _next_id() -> int:
    return max((int(order.get("id", 0)) for order in _orders()), default=0) + 1


def _pick(values: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = values.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def order_scope(order: dict[str, Any]) -> tuple[str, str]:
    return (
        str(order.get("赛事") or "").strip(),
        str(order.get("队伍名称") or "").strip(),
    )


def _latest_order(event: str, team_name: str) -> dict[str, Any] | None:
    for order in reversed(_orders()):
        if (normalize(order.get("赛事")) == normalize(event)
                and normalize(order.get("队伍名称")) == normalize(team_name)):
            return order
    return None


def _supplement_for_request(order: dict[str, Any], request_id: str) -> dict[str, Any] | None:
    key = normalize(request_id)
    if not key:
        return None
    for item in order.get("补交记录", []):
        if normalize(item.get("request_id")) == key:
            return item
    return None


def _supplement_team(order: dict[str, Any]) -> dict[str, Any] | None:
    """补录对应的报名记录：必须是同一赛事、同一队伍，且仍待审核。"""
    event, team_name = order_scope(order)
    for item in reversed(order.get("补交记录", [])):
        team = store.find("team", int(item.get("team_id", 0)))
        if team is None:
            continue
        if (normalize(team.get("队伍名称")) == normalize(team_name)
                and normalize(team.get("关联赛事")) == normalize(event)
                and team_status(team) == PENDING):
            return team
    return None


def _audit_team(team: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    from app.services import service_for

    team_service = service_for("team")
    if team_service is None:
        return None, "team 服务未注册"
    return team_service.run_action(int(team["id"]), "审核资格")


def _matching_checkins(event: str, team_name: str) -> list[dict[str, Any]]:
    rows = store.rows("team_checkin")
    result: list[dict[str, Any]] = []
    for checkin in rows:
        if normalize(checkin.get("队伍名称")) != normalize(team_name):
            continue
        if event and normalize(checkin.get("关联赛事")) != normalize(event):
            continue
        result.append(checkin)
    return result


def order_view(order: dict[str, Any]) -> dict[str, Any]:
    """注册单对外视图：同时给出中文业务字段和便于程序读取的别名。"""
    event, team_name = order_scope(order)
    receipt = order.get("跳过回执") or None
    skipped = bool(receipt)
    status = str(order.get("status") or "")
    can_continue = (not skipped) and status in OPEN_STATUSES
    audited_ids = list(order.get("审核对象", []))
    audited_teams = [
        team for team in (store.find("team", int(team_id)) for team_id in audited_ids)
        if team is not None
    ]
    supplements = list(order.get("补交记录", []))
    runs = list(order.get("运行记录", []))
    last_run = dict(runs[-1]) if runs else {}
    audited_names = [str(team.get("队伍名称", "")) for team in audited_teams]
    if skipped:
        next_step = "另开注册单办理"
    elif status == "已完成":
        next_step = "无需继续办理"
    elif status == "已取消":
        next_step = "先恢复或另开注册单"
    elif not runs:
        next_step = "待接单办理"
    elif last_run.get("checkin_confirmed"):
        next_step = "无需继续办理"
    elif not last_run.get("audited_team_ids"):
        next_step = "重新进入核对，再办理审核与报到"
    else:
        next_step = "核对已审核对象，补齐报到单后重试"
    return {
        **order,
        "order_id": order.get("id"),
        "event": event,
        "team_name": team_name,
        "skip_receipt": receipt,
        "skipped": skipped,
        "skip_reason": str(order.get("跳过原因") or ""),
        "audited_team_ids": audited_ids,
        "audited_teams": audited_teams,
        "audited_team_names": audited_names,
        "last_run": last_run,
        "runs": runs,
        "supplements": supplements,
        "can_continue_current": can_continue,
        "can_continue": can_continue,
        "need_new_order": skipped or status in {"已跳过", "已完成", "已取消"},
        "next_step": next_step,
        "pending": status in OPEN_STATUSES,
    }


def create_order(values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
    event = _pick(values, "赛事", "关联赛事", "event", "赛事名称")
    team_name = _pick(values, "队伍名称", "队伍", "team_name", "team")
    leader = _pick(values, "领队", "领队姓名", "leader")
    request_id = _pick(values, "报名请求号", "request_id", "请求号")
    missing: list[str] = []
    if not team_name:
        missing.append("队伍名称")
    if not event:
        missing.append("赛事")
    if missing:
        return None, missing

    # 同一请求号重复建单直接返回原单，避免网络重试产生两张注册单。
    if request_id:
        for order in _orders():
            if (normalize(order.get("报名请求号")) == normalize(request_id)
                    and normalize(order.get("赛事")) == normalize(event)
                    and normalize(order.get("队伍名称")) == normalize(team_name)):
                return order, []

    order = {
        "id": _next_id(),
        "status": "待办理",
        "pending": True,
        "abnormal": False,
        "赛事": event,
        "队伍名称": team_name,
        "领队": leader,
        "报名请求号": request_id,
        "跳过回执": None,
        "跳过原因": "",
        "审核对象": [],
        "补交记录": [],
        "运行记录": [],
        "创建时间": _now(),
        "更新时间": _now(),
        "备注说明": _pick(values, "备注说明", "remark"),
    }
    _orders().append(order)
    return order, []


def find_open_order(event: str, team_name: str) -> dict[str, Any] | None:
    """找到可继续办理的注册单（未出跳过回执）。"""
    for order in reversed(_orders()):
        if (normalize(order.get("赛事")) == normalize(event)
                and normalize(order.get("队伍名称")) == normalize(team_name)
                and str(order.get("status")) in OPEN_STATUSES
                and not order.get("跳过回执")):
            return order
    return None


def qualification_preview(order: dict[str, Any]) -> dict[str, Any]:
    """只读资格查询：不审核、不确认报到、不出跳过回执。"""
    event, team_name = order_scope(order)
    pending = find_pending_qualifications(event, team_name)
    passed = find_passed_qualifications(event, team_name)
    return {
        "order_id": order.get("id"),
        "event": event,
        "team_name": team_name,
        "pending": pending,
        "pending_team_ids": [int(team["id"]) for team in pending],
        "passed": passed,
        "passed_team_ids": [int(team["id"]) for team in passed],
        "has_qualification": bool(pending or passed),
        "can_continue_current": bool(order_view(order)["can_continue_current"]),
        "need_new_order": bool(order_view(order)["need_new_order"]),
        "skip_receipt": order.get("跳过回执") or None,
        "message": (
            f"当次找到 {len(pending)} 条待审核、{len(passed)} 条已通过的同赛事同队伍报名资格"
            if pending or passed
            else f"当次未找到赛事「{event}」队伍「{team_name}」的报名资格"
        ),
    }


def _issue_skip_receipt(order: dict[str, Any], run: dict[str, Any]) -> None:
    receipt = {
        "receipt_id": f"SKIP-{order.get('id')}-{len(order.get('运行记录', []))}",
        "order_id": order.get("id"),
        "run_id": run.get("run_id"),
        "event": order.get("赛事"),
        "team_name": order.get("队伍名称"),
        "reason": SKIP_REASON,
        "issued_at": _now(),
        "message": (
            f"注册单 {order.get('id')} 当次没有赛事「{order.get('赛事')}」"
            f"队伍「{order.get('队伍名称')}」的待审核报名资格，已登记跳过回执；"
            "补交报名后如需办理请另开注册单"
        ),
    }
    order["跳过回执"] = receipt
    order["跳过原因"] = SKIP_REASON
    order["status"] = "已跳过"
    order["pending"] = False
    order["更新时间"] = receipt["issued_at"]
    run["skip_reason"] = SKIP_REASON
    run["skip_receipt_id"] = receipt["receipt_id"]


def process_order(
    order_id: int,
    request_id: str | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """接单/重试一次注册单：审核入口 → 报到确认，或登记跳过回执。"""
    order = find_order(order_id)
    if order is None:
        return None, f"注册单 {order_id} 不存在"
    status = str(order.get("status") or "")
    if status == "已取消":
        return order_view(order), f"注册单 {order_id} 已取消，不能继续办理"
    if status == "已完成":
        return order_view(order), f"注册单 {order_id} 已完成"
    if order.get("跳过回执") or status == "已跳过":
        view = order_view(order)
        return view, (
            f"注册单 {order_id} 已登记跳过回执（{view.get('skip_reason')}），"
            "补交报名不能塞回当次，需另开注册单办理"
        )

    event, team_name = order_scope(order)
    run: dict[str, Any] = {
        "run_id": f"RUN-{order.get('id')}-{len(order.get('运行记录', [])) + 1}",
        "started_at": _now(),
        "request_id": str(request_id or ""),
        "event": event,
        "team_name": team_name,
        "audited_team_ids": [],
        "skip_reason": "",
        "checkin_id": None,
        "checkin_confirmed": False,
    }
    order.setdefault("运行记录", []).append(run)
    order["更新时间"] = run["started_at"]

    pending = find_pending_qualifications(event, team_name)
    passed = find_passed_qualifications(event, team_name)

    # 同一请求的补录已经到达时，即使本轮查询发生在补录落库之前，
    # 也以补录记录为准，不能把空结果当成跳过回执发出去。
    supplement = _supplement_for_request(order, request_id or "")
    if not pending:
        supplemented = _supplement_team(order)
        if supplemented is not None:
            pending = [supplemented]
        elif supplement is not None:
            # 同一请求的补录已登记，但报名资格还没落到可审核状态：
            # 这属于「查询空结果」与「同一请求补录」的并发冲突，先不出跳过回执，
            # 保留注册单让值班员重新进入核对。
            order["status"] = "办理中"
            order["pending"] = True
            run["skip_reason"] = "同一请求的补录已到达但资格尚不可审核，未出跳过回执"
            return order_view(order), (
                f"注册单 {order_id} 的同一请求补录 {supplement.get('request_id')} 已到达，"
                "但报名资格尚不可审核；本轮未出跳过回执，请重新核对后再办理"
            )

    if not pending and not passed:
        _issue_skip_receipt(order, run)
        view = order_view(order)
        return view, view["skip_receipt"]["message"]

    audited_ids: list[int] = []
    for team in pending:
        entry, _message = _audit_team(team)
        if entry is not None:
            audited_ids.append(int(team["id"]))
    if audited_ids:
        existing = [int(value) for value in order.get("审核对象", [])]
        order["审核对象"] = sorted(set(existing + audited_ids))
    run["audited_team_ids"] = audited_ids

    # 审核后重新按同一赛事、同一队伍核对资格；没有资格通过就不碰报到单。
    passed = find_passed_qualifications(event, team_name)
    if not passed:
        order["status"] = "办理中"
        order["pending"] = True
        run["skip_reason"] = "报名资格审核未通过，未确认报到"
        return order_view(order), (
            f"注册单 {order_id} 未取得赛事「{event}」队伍「{team_name}」的资格通过，"
            "未确认任何报到单"
        )

    order["status"] = "办理中"
    order["pending"] = True
    order["跳过回执"] = None
    order["跳过原因"] = ""

    checkins = [
        checkin for checkin in _matching_checkins(event, team_name)
        if str(checkin.get("status")) == "待确认"
    ]
    if not checkins:
        order["status"] = "已审核待报到"
        run["note"] = "已审核资格，但没有同赛事同队伍的待确认报到单"
        return order_view(order), (
            f"注册单 {order_id} 已审核赛事「{event}」队伍「{team_name}」的报名资格，"
            "但未找到对应的待确认报到单"
        )

    from app.services import service_for

    checkin_service = service_for("team_checkin")
    if checkin_service is None:
        return order_view(order), "team_checkin 服务未注册"

    confirmed: list[int] = []
    last_message = ""
    for checkin in checkins:
        entry, message = checkin_service.run_action(int(checkin["id"]), "确认报到")
        last_message = message
        if entry is not None:
            confirmed.append(int(checkin["id"]))
    if confirmed:
        order["status"] = "已完成"
        order["pending"] = False
        run["checkin_id"] = confirmed[0]
        run["checkin_confirmed"] = True
        run["checkin_ids"] = confirmed
        return order_view(order), (
            f"注册单 {order_id} 已完成：审核队伍「{team_name}」（赛事「{event}」），"
            f"确认报到单 {', '.join(str(cid) for cid in confirmed)}"
        )

    order["status"] = "已审核待报到"
    run["checkin_error"] = last_message
    return order_view(order), (
        f"注册单 {order_id} 已审核队伍「{team_name}」的资格，但报到确认被拦下：{last_message}"
    )


def supplement_order(
    order_id: int,
    values: dict[str, Any],
    request_id: str | None = None,
) -> tuple[dict[str, Any] | None, str, bool]:
    """补交报名：返回 (注册单视图, 说明, 是否为同一请求的幂等重放)。"""
    order = find_order(order_id)
    if order is None:
        return None, f"注册单 {order_id} 不存在", False

    event, team_name = order_scope(order)
    submitted_event = _pick(values, "赛事", "关联赛事", "event", "赛事名称")
    submitted_team = _pick(values, "队伍名称", "队伍", "team_name", "team")
    request_key = str(request_id or _pick(values, "报名请求号", "request_id", "请求号")).strip()

    if submitted_event and normalize(submitted_event) != normalize(event):
        return order_view(order), (
            f"跨赛事补录已拦下：注册单赛事「{event}」，补录赛事「{submitted_event}」"
        ), False
    if submitted_team and normalize(submitted_team) != normalize(team_name):
        return order_view(order), (
            f"补录队伍与注册单不一致：注册单队伍「{team_name}」，补录队伍「{submitted_team}」"
        ), False

    existing = _supplement_for_request(order, request_key)
    if existing is not None:
        return order_view(order), (
            f"同一补录请求 {request_key} 已受理（队伍 {existing.get('team_id')}），"
            "按幂等处理，不重复登记"
        ), True

    if order.get("跳过回执") or str(order.get("status")) == "已跳过":
        view = order_view(order)
        return view, (
            f"注册单 {order_id} 已登记跳过回执（{view.get('skip_reason')}），"
            "当次不能继续，补交报名需另开注册单办理"
        ), False
    if str(order.get("status")) in {"已完成", "已取消"}:
        view = order_view(order)
        return view, f"注册单 {order_id} 状态为「{order.get('status')}」，补交报名需另开注册单", False

    # 同一赛事、同一队伍已有待审核报名时，直接沿用，避免重复报名记录。
    pending = find_pending_qualifications(event, team_name)
    if pending:
        team = pending[0]
    else:
        from app.services import service_for

        team_service = service_for("team")
        if team_service is None:
            return order_view(order), "team 服务未注册", False
        payload = dict(values)
        payload["队伍名称"] = team_name
        payload["关联赛事"] = event
        payload.setdefault("报名日期", datetime.now().strftime("%Y-%m-%d"))
        entry, missing = team_service.create_entry(payload)
        if entry is None:
            return order_view(order), f"补交报名失败：缺少必填字段 {'、'.join(missing)}", False
        team = entry
        # 补交的报名从待审核开始，不能直接放行。
        team["status"] = PENDING
        team["审核状态"] = PENDING
        team["pending"] = True
        team["abnormal"] = False

    record = {
        "request_id": request_key or f"SUP-{order.get('id')}-{len(order.get('补交记录', [])) + 1}",
        "team_id": int(team["id"]),
        "team_name": str(team.get("队伍名称") or team_name),
        "event": event,
        "submitted_at": _now(),
        "status": team_status(team) or PENDING,
    }
    order.setdefault("补交记录", []).append(record)
    if str(order.get("status")) == "已审核待报到":
        order["status"] = "办理中"
    else:
        order["status"] = "待办理"
    order["pending"] = True
    order["更新时间"] = record["submitted_at"]
    view = order_view(order)
    return view, (
        f"补交报名已登记：赛事「{event}」队伍「{team_name}」报名单 {team['id']} 待审核，"
        "可以回到当次注册单继续办理"
    ), False


def lookup_orders(
    *,
    event: str = "",
    team_name: str = "",
    request_id: str = "",
) -> list[dict[str, Any]]:
    key_event = normalize(event)
    key_team = normalize(team_name)
    key_request = normalize(request_id)
    result: list[dict[str, Any]] = []
    for order in _orders():
        if key_event and normalize(order.get("赛事")) != key_event:
            continue
        if key_team and normalize(order.get("队伍名称")) != key_team:
            continue
        if key_request:
            matching = normalize(order.get("报名请求号")) == key_request
            matching = matching or any(
                normalize(item.get("request_id")) == key_request
                for item in order.get("补交记录", [])
            )
            if not matching:
                continue
        result.append(order_view(order))
    return result


def latest_order_raw(event: str, team_name: str) -> dict[str, Any] | None:
    """按赛事、队伍取最近一张注册单原始记录（含已登记跳过回执的）。"""
    return _latest_order(event, team_name)


def latest_order_for(event: str, team_name: str) -> dict[str, Any] | None:
    order = _latest_order(event, team_name)
    return order_view(order) if order else None


class TeamRegistrationService(BaseModuleService):
    """注册单领域服务：登记、查询和动作统一委托给注册办理逻辑。"""

    MODULE = ORDER_MODULE
    ENTITY = "注册单"
    OPERATION_TERM = "办理注册"
    LIST_FIELDS = [
        "赛事", "队伍名称", "领队", "报名请求号",
        "跳过原因", "创建时间", "更新时间", "备注说明",
    ]
    REQUIRED_FIELDS = ["赛事", "队伍名称"]
    STATUS_ORDER = ["待办理", "办理中", "已审核待报到", "已跳过", "已完成", "已取消"]
    ACTION_RULES = {
        "办理注册": "办理中",
        "登记跳过回执": "已跳过",
        "继续办理": "办理中",
        "取消注册": "已取消",
    }
    NEGATIVE_ACTIONS = []

    def _view_rows(self) -> list[dict[str, Any]]:
        return [order_view(order) for order in _orders()]

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        rows = self._view_rows()
        for field, expected in (filters or {}).items():
            if field in self.LIST_FIELDS:
                rows = [
                    row for row in rows
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
        if keyword:
            rows = [
                row for row in rows
                if keyword.casefold() in str(row.get("队伍名称", "")).casefold()
                or keyword.casefold() in str(row.get("赛事", "")).casefold()
            ]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        order = find_order(entry_id)
        return order_view(order) if order else None

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        order, missing = create_order(values)
        if order is None:
            return None, missing
        return order_view(order), []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        order = find_order(entry_id)
        if order is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action in {"办理注册", "继续办理", "登记跳过回执"}:
            if order.get("跳过回执"):
                view = order_view(order)
                return view, (
                    f"注册单 {entry_id} 已登记跳过回执（{view.get('skip_reason')}），"
                    "需另开注册单办理"
                )
            if action == "登记跳过回执":
                event, team_name = order_scope(order)
                if find_pending_qualifications(event, team_name):
                    return order_view(order), (
                        f"赛事「{event}」队伍「{team_name}」仍有待审核报名资格，"
                        "不能登记跳过回执，请直接办理注册"
                    )
            return process_order(entry_id)
        if action == "取消注册":
            order["status"] = "已取消"
            order["pending"] = False
            order["更新时间"] = _now()
            return order_view(order), f"{self.ENTITY} {entry_id} 已取消"
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    def domain_snapshot(self) -> dict[str, Any]:
        rows = _orders()
        return {
            "module": self.MODULE,
            "entity": self.ENTITY,
            "artifact": "队伍注册单",
            "count": len(rows),
            "by_status": {
                status: sum(1 for row in rows if row.get("status") == status)
                for status in self.STATUS_ORDER
            },
            "abnormal": sum(1 for row in rows if row.get("abnormal")),
        }
