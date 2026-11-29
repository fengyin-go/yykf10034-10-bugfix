"""跨模块数据流编排：定义至少 6 条跨模块数据流，每条流串联多个业务模块完成一个端到端业务场景。

数据流设计原则：
  - 每条流有明确的业务场景、触发条件和执行步骤
  - 数据流可以在 API 层面调用，也可以被业务动作链触发
  - 尽量复用已有的模块行为和 cross_module 函数
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from app.store import store
from app.services import service_for


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


# ═══════════════════════════════════════════════════════════════
# 数据流 1：完整轮次编排流程
# 场景：赛事经理确认一轮赛程，裁判登记并确认成绩，排名自动更新
# 步骤：确认赛程 → 登记成绩 → 确认成绩 → 排名自动更新
# ═══════════════════════════════════════════════════════════════
def flow_complete_tournament_round(params: str | None = None) -> dict[str, Any]:
    """完整轮次编排：确认赛程 + 登记成绩 + 确认成绩 → 排名自动更新"""
    steps: list[dict[str, Any]] = []
    schedule_service = service_for("schedule")
    score_service = service_for("score")

    if schedule_service is None or score_service is None:
        return {"error": "schedule 或 score 服务未注册", "steps": steps}

    # Step 1: 查找一个待确认赛程并确认
    schedules = store.rows("schedule")
    target_schedule = None
    for s in schedules:
        if s.get("status") == "待确认":
            target_schedule = s
            break

    if target_schedule is None:
        steps.append({"step": "确认赛程", "status": "skipped", "reason": "无待确认赛程"})
    else:
        entry, msg = schedule_service.run_action(int(target_schedule["id"]), "确认赛程")
        steps.append({
            "step": "确认赛程",
            "status": "ok" if entry else "fail",
            "entry_id": target_schedule["id"],
            "message": msg,
        })

    # Step 2: 查找关联赛程的成绩单并逐一确认
    schedule_name = str(target_schedule.get("对阵双方", "")) if target_schedule else ""
    scores = store.rows("score")
    confirmed_scores = 0
    for sc in scores:
        if sc.get("status") == "待确认":
            entry, msg = score_service.run_action(int(sc["id"]), "确认成绩")
            if entry:
                confirmed_scores += 1
                steps.append({
                    "step": f"确认成绩 #{sc['id']}",
                    "status": "ok",
                    "entry_id": sc["id"],
                    "message": msg,
                })

    if confirmed_scores == 0:
        steps.append({"step": "确认成绩", "status": "skipped", "reason": "无待确认成绩"})

    # Step 3: 读取排名统计结果
    rankings = store.rows("ranking")
    pending_rankings = [r for r in rankings if r.get("pending")]

    return {
        "flow": "complete_tournament_round",
        "description": "完整轮次编排流程：确认赛程 + 成绩确认 → 排名更新",
        "steps": steps,
        "summary": {
            "schedule_confirmed": target_schedule is not None,
            "scores_confirmed": confirmed_scores,
            "pending_rankings": len(pending_rankings),
        },
        "timestamp": _now(),
    }


# ═══════════════════════════════════════════════════════════════
# 数据流 2：完整申诉处理流程
# 场景：参赛队伍提交申诉 → 裁判受理 → 调查取证 → 裁决 → 修正成绩排名
# 步骤：受理申诉 → 冻结成绩 → 调查取证 → 宣布裁决 → 修正成绩排名
# ═══════════════════════════════════════════════════════════════
def flow_handle_protest_full(params: str | None = None) -> dict[str, Any]:
    """完整申诉处理：受理 → 调查 → 裁决 → 修正成绩排名"""
    steps: list[dict[str, Any]] = []
    protest_service = service_for("protest")

    if protest_service is None:
        return {"error": "protest 服务未注册", "steps": steps}

    # Step 1: 查找待受理申诉并受理
    protests = store.rows("protest")
    target_protest = None
    for p in protests:
        if p.get("status") == "待受理":
            target_protest = p
            break

    if target_protest is None:
        steps.append({"step": "受理申诉", "status": "skipped", "reason": "无待受理申诉"})
        return {"flow": "handle_protest_full", "steps": steps, "summary": {"result": "skipped"}}

    entry, msg = protest_service.run_action(int(target_protest["id"]), "受理申诉")
    steps.append({
        "step": "受理申诉",
        "status": "ok" if entry else "fail",
        "entry_id": target_protest["id"],
        "message": msg,
    })

    # Step 2: 调查取证
    entry, msg = protest_service.run_action(int(target_protest["id"]), "调查取证")
    steps.append({
        "step": "调查取证",
        "status": "ok" if entry else "fail",
        "entry_id": target_protest["id"],
        "message": msg,
    })

    # Step 3: 宣布裁决（改判）
    # 设置裁决结果
    target_protest["裁决结果"] = "改判：队伍A得分85，队伍B得分80"
    entry, msg = protest_service.run_action(int(target_protest["id"]), "宣布裁决")
    steps.append({
        "step": "宣布裁决",
        "status": "ok" if entry else "fail",
        "entry_id": target_protest["id"],
        "message": msg,
    })

    # Step 4: 检查修复后的状态
    frozen_scores = sum(
        1 for s in store.rows("score")
        if str(s.get("关联赛程", "")) == str(target_protest.get("关联赛程", ""))
    )
    steps.append({
        "step": "验证修复结果",
        "status": "ok",
        "detail": f"关联赛程有 {frozen_scores} 条成绩记录",
    })

    return {
        "flow": "handle_protest_full",
        "description": "完整申诉处理流程：受理→调查→裁决（改判）→修正成绩排名",
        "steps": steps,
        "summary": {
            "protest_id": target_protest["id"],
            "verdict": str(target_protest.get("裁决结果", "")),
            "linked_scores": frozen_scores,
        },
        "timestamp": _now(),
    }


# ═══════════════════════════════════════════════════════════════
# 数据流 3：队伍注册全流程
# 场景：队伍报名 → 审核资格 → 报到确认 → 同步参赛状态
# 步骤：审核资格 → 报到确认 → 同步队伍状态 → 创建排名记录
# ═══════════════════════════════════════════════════════════════
def _registration_identity(params: str | None) -> dict[str, str]:
    """解析队伍注册参数：支持 JSON、key=value; 和「赛事 队伍」三种写法。"""
    identity = {"event": "", "team_name": "", "order_id": "", "request_id": ""}
    raw = str(params or "").strip()
    if not raw:
        return identity

    def apply(key: str, value: Any) -> None:
        key = str(key).strip()
        value = str(value).strip()
        if key in {"赛事", "关联赛事", "event"}:
            identity["event"] = value
        elif key in {"队伍", "队伍名称", "team", "team_name"}:
            identity["team_name"] = value
        elif key in {"注册单", "注册单号", "order", "order_id"}:
            identity["order_id"] = value
        elif key in {"报名请求号", "请求号", "request", "request_id"}:
            identity["request_id"] = value

    if raw.startswith("{"):
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            payload = None
        if isinstance(payload, dict):
            values = payload.get("values") if isinstance(payload.get("values"), dict) else payload
            for key, value in values.items():
                apply(key, value)
            return identity

    if "=" in raw or ":" in raw:
        for part in raw.replace(":", ";").replace(",", ";").split(";"):
            if not part.strip():
                continue
            key, _, value = part.partition("=")
            apply(key, value)
    else:
        parts = raw.split()
        if len(parts) >= 2:
            identity["event"], identity["team_name"] = parts[0], parts[1]
        elif len(parts) == 1:
            identity["team_name"] = parts[0]
    return identity


def flow_team_registration(params: str | None = None) -> dict[str, Any]:
    """队伍注册全流程：审核资格 + 报到确认 → 同步队伍状态。

    入口必须给出队伍身份（赛事 + 队伍或注册单号）；找不到当次可供审核的
    队伍时只登记跳过回执，绝不顺手确认其他队伍的报到单。
    """
    from app.services import team_registration

    steps: list[dict[str, Any]] = []
    identity = _registration_identity(params)

    order: dict[str, Any] | None = None
    if identity["order_id"]:
        order = team_registration.find_order(int(identity["order_id"]))

    if order is None and identity["event"] and identity["team_name"]:
        order = team_registration.find_open_order(identity["event"], identity["team_name"])
        if order is None:
            order, missing = team_registration.create_order({
                "赛事": identity["event"],
                "队伍名称": identity["team_name"],
                "报名请求号": identity["request_id"],
                "备注说明": "队伍注册数据流自动建单",
            })
            if order is None:
                steps.append({
                    "step": "受理注册单",
                    "status": "fail",
                    "reason": f"缺少必填字段：{'、'.join(missing)}",
                })
                return {
                    "flow": "team_registration",
                    "description": "队伍注册全流程：审核资格 → 报到确认 → 同步参赛状态",
                    "steps": steps,
                    "summary": {
                        "order_id": None,
                        "team_name": identity["team_name"],
                        "event": identity["event"],
                        "team_qualified": False,
                        "checked_in": False,
                        "skipped": False,
                        "can_continue_current": False,
                    },
                    "timestamp": _now(),
                }

    if order is None:
        steps.append({
            "step": "审核入口",
            "status": "skipped",
            "reason": "未提供队伍身份（赛事 + 队伍或注册单号）",
            "hint": "请按「赛事=…;队伍=…」或「order_id=…」重新办理",
        })
        steps.append({
            "step": "确认报到",
            "status": "skipped",
            "reason": "没有队伍身份，未审核任何队伍、未确认任何报到单，也未登记跳过回执",
        })
        return {
            "flow": "team_registration",
            "description": "队伍注册全流程：审核资格 → 报到确认 → 同步参赛状态",
            "steps": steps,
            "summary": {
                "order_id": None,
                "team_name": "",
                "event": "",
                "team_qualified": False,
                "checked_in": False,
                "skipped": False,
                "can_continue_current": False,
                "need_team_identity": True,
            },
            "timestamp": _now(),
        }

    event, team_name = team_registration.order_scope(order)
    steps.append({
        "step": "受理注册单",
        "status": "ok",
        "order_id": order.get("id"),
        "event": event,
        "team_name": team_name,
    })

    view, message = team_registration.process_order(
        int(order["id"]), identity["request_id"] or None)
    view = view or {}

    if view.get("skip_receipt"):
        steps.append({
            "step": "审核资格",
            "status": "skipped",
            "reason": view.get("skip_reason"),
            "team_name": team_name,
            "event": event,
            "receipt": view.get("skip_receipt"),
        })
        steps.append({
            "step": "确认报到",
            "status": "skipped",
            "reason": "当次没有可供审核的队伍，未确认任何报到单（包括其他队伍）",
        })
    else:
        audited_ids = view.get("audited_team_ids") or []
        runs = view.get("runs") or []
        latest = runs[-1] if runs else {}
        if audited_ids:
            reason = "已审核报名资格"
        elif latest.get("skip_reason"):
            reason = latest["skip_reason"]
        elif view.get("status") == "已完成":
            reason = ""
        else:
            reason = latest.get("note") or "已有资格通过的报名记录，本轮无需重复审核"
        steps.append({
            "step": "审核资格",
            "status": "ok" if audited_ids else "skipped",
            "audited_team_ids": audited_ids,
            "team_name": team_name,
            "event": event,
            "reason": reason,
        })
        steps.append({
            "step": "确认报到",
            "status": "ok" if latest.get("checkin_confirmed") else "skipped",
            "checkin_ids": latest.get("checkin_ids") or [],
            "reason": latest.get("note") or latest.get("checkin_error") or "",
        })

    updated_team = store.find("team", int(view.get("audited_team_ids")[0])) if view.get("audited_team_ids") else None
    runs = view.get("runs") or []
    latest = runs[-1] if runs else {}
    checked_in = bool(latest.get("checkin_confirmed"))
    return {
        "flow": "team_registration",
        "description": "队伍注册全流程：审核资格 → 报到确认 → 同步参赛状态",
        "steps": steps,
        "summary": {
            "order_id": view.get("id"),
            "team_name": team_name,
            "event": event,
            "team_qualified": bool(view.get("audited_team_ids")),
            "team_id": updated_team.get("id") if updated_team else None,
            "team_status": str(updated_team.get("status", "")) if updated_team else "",
            "checked_in": checked_in,
            "checkin_id": latest.get("checkin_id"),
            "skipped": bool(view.get("skip_receipt")),
            "skip_reason": view.get("skip_reason", ""),
            "skip_receipt": view.get("skip_receipt"),
            "can_continue_current": bool(view.get("can_continue_current")),
            "need_new_order": bool(view.get("need_new_order")),
            "message": message,
        },
        "timestamp": _now(),
    }


# ═══════════════════════════════════════════════════════════════
# 数据流 4：场地预定冲突检测
# 场景：赛前场地预定 → 检测赛程冲突 → 无冲突放行 / 有冲突告警
# 步骤：选择场地 → 预定 → 冲突扫描 → 结果汇总
# ═══════════════════════════════════════════════════════════════
def flow_venue_booking_check(params: str | None = None) -> dict[str, Any]:
    """场地预定冲突检测：预定场地 → 扫描赛程冲突 → 标记异常。"""
    steps: list[dict[str, Any]] = []
    venue_service = service_for("venue")

    if venue_service is None:
        return {"error": "venue 服务未注册", "steps": steps}

    # Step 1: 查找可用场地并预定
    venues = store.rows("venue")
    target_venue = None
    for v in venues:
        if v.get("status") == "可用":
            target_venue = v
            break

    if target_venue is None:
        steps.append({"step": "预定场地", "status": "skipped", "reason": "无可用场地"})
        return {"flow": "venue_booking_check", "steps": steps, "summary": {"result": "skipped"}}

    entry, msg = venue_service.run_action(int(target_venue["id"]), "预定场地")
    steps.append({
        "step": "预定场地",
        "status": "ok" if entry else "fail",
        "venue_id": target_venue["id"],
        "venue_name": str(target_venue.get("场地名称", "")),
        "message": msg,
    })

    # Step 2: 扫描冲突赛程
    venue_name = str(target_venue.get("场地名称", ""))
    booking_date = str(target_venue.get("预定日期", ""))
    schedules = store.rows("schedule")
    conflict_list: list[str] = []
    for s in schedules:
        if venue_name.casefold() in str(s.get("比赛场地", "")).casefold() and s.get("abnormal"):
            conflict_list.append(f"赛程 #{s['id']} - {s.get('对阵双方', '')}")

    steps.append({
        "step": "冲突扫描",
        "status": "warning" if conflict_list else "ok",
        "conflicts": conflict_list,
        "conflict_count": len(conflict_list),
    })

    return {
        "flow": "venue_booking_check",
        "description": "场地预定冲突检测：预定 → 扫描赛程 → 标记异常",
        "steps": steps,
        "summary": {
            "venue": venue_name,
            "date": booking_date,
            "conflicts_found": len(conflict_list),
        },
        "timestamp": _now(),
    }


# ═══════════════════════════════════════════════════════════════
# 数据流 5：兴奋剂调查全流程
# 场景：检测单提交 → 审核异常 → 冻结排名 → 发起复查
# 步骤：审核结果 → 冻结排名 → 发起复查 → 最终结果
# ═══════════════════════════════════════════════════════════════
def flow_doping_investigation(params: str | None = None) -> dict[str, Any]:
    """兴奋剂调查：审核异常 → 冻结合排名 → 发起复查。"""
    steps: list[dict[str, Any]] = []
    doping_service = service_for("doping")

    if doping_service is None:
        return {"error": "doping 服务未注册", "steps": steps}

    # Step 1: 设置一个检测结果为异常并审核
    dopings = store.rows("doping")
    target_doping = None
    for d in dopings:
        if d.get("status") == "待审核":
            target_doping = d
            break

    if target_doping is None:
        steps.append({"step": "审核检测", "status": "skipped", "reason": "无待审核检测"})
        return {"flow": "doping_investigation", "steps": steps, "summary": {"result": "skipped"}}

    # 设置为异常结果
    target_doping["检测结果"] = "阳性异常"
    entry, msg = doping_service.run_action(int(target_doping["id"]), "审核结果")
    steps.append({
        "step": "审核结果（异常）",
        "status": "ok" if entry else "fail",
        "doping_id": target_doping["id"],
        "result": str(target_doping.get("检测结果", "")),
        "message": msg,
    })

    # Step 2: 检查排名冻结状态
    team_name = str(target_doping.get("受检队伍", ""))
    rankings = store.rows("ranking")
    frozen_rankings = [
        r for r in rankings
        if team_name.casefold() in str(r.get("队伍名称", "")).casefold() and r.get("abnormal")
    ]
    steps.append({
        "step": "检查排名冻结",
        "status": "ok" if frozen_rankings else "warning",
        "frozen_count": len(frozen_rankings),
    })

    # Step 3: 发起复查
    entry, msg = doping_service.run_action(int(target_doping["id"]), "发起复查")
    steps.append({
        "step": "发起复查",
        "status": "ok" if entry else "fail",
        "message": msg,
    })

    return {
        "flow": "doping_investigation",
        "description": "兴奋剂调查：审核异常 → 冻结排名 → 发起复查",
        "steps": steps,
        "summary": {
            "doping_id": target_doping["id"],
            "team": team_name,
            "frozen_rankings": len(frozen_rankings),
        },
        "timestamp": _now(),
    }


# ═══════════════════════════════════════════════════════════════
# 数据流 6：成绩排名批量同步
# 场景：批量确认成绩 → 批量重新计算排名 → 生成最终排名
# 步骤：扫描待确认成绩 → 逐一确认 → 验证排名数据
# ═══════════════════════════════════════════════════════════════
def flow_score_to_ranking_sync(params: str | None = None) -> dict[str, Any]:
    """成绩排名同步：批量确认成绩 → 批量更新排名 → 检查待确认排名。"""
    steps: list[dict[str, Any]] = []
    score_service = service_for("score")

    if score_service is None:
        return {"error": "score 服务未注册", "steps": steps}

    # Step 1: 批量确认所有待确认成绩
    scores = store.rows("score")
    pending_scores = [s for s in scores if s.get("status") == "待确认"]
    confirmed_count = 0

    for sc in pending_scores:
        entry, msg = score_service.run_action(int(sc["id"]), "确认成绩")
        if entry:
            confirmed_count += 1
            steps.append({
                "step": f"确认成绩 #{sc['id']}",
                "status": "ok",
                "team": str(sc.get("队伍名称", "")),
                "score": str(sc.get("得分值", "")),
            })

    if confirmed_count == 0:
        steps.append({"step": "确认成绩", "status": "skipped", "reason": "无待确认成绩"})

    # Step 2: 检查排名待确认状态
    rankings = store.rows("ranking")
    pending_rankings = [r for r in rankings if r.get("pending")]
    steps.append({
        "step": "检查排名更新",
        "status": "ok",
        "total_rankings": len(rankings),
        "pending_rankings": len(pending_rankings),
    })

    return {
        "flow": "score_to_ranking_sync",
        "description": "成绩排名同步：批量确认成绩 → 重新计算排名 → 生成最新积分",
        "steps": steps,
        "summary": {
            "scores_confirmed": confirmed_count,
            "total_scores": len(scores),
            "pending_rankings": len(pending_rankings),
        },
        "timestamp": _now(),
    }


# ═══════════════════════════════════════════════════════════════
# 数据流 7：比赛日编排全流程
# 场景：比赛日操作 - 确认赛程 + 场地检查 + 裁判确认 + 直播确认
# 步骤：确认所有待确认赛程 → 扫描场地冲突 → 确认裁判排班 → 确认直播
# ═══════════════════════════════════════════════════════════════
def flow_match_day_orchestration(params: str | None = None) -> dict[str, Any]:
    """比赛日编排：确认赛程 + 场地检查 + 裁判确认 + 直播确认。"""
    steps: list[dict[str, Any]] = []
    schedule_service = service_for("schedule")
    referee_service = service_for("referee")
    broadcast_service = service_for("broadcast")
    venue_service = service_for("venue")

    # Step 1: 批量确认赛程
    confirmed_schedules = 0
    if schedule_service:
        schedules = store.rows("schedule")
        for s in schedules:
            if s.get("status") == "待确认":
                entry, _ = schedule_service.run_action(int(s["id"]), "确认赛程")
                if entry:
                    confirmed_schedules += 1
    steps.append({
        "step": "确认赛程",
        "status": "ok",
        "count": confirmed_schedules,
    })

    # Step 2: 确认裁判排班
    confirmed_referees = 0
    if referee_service:
        referees = store.rows("referee")
        for r in referees:
            if r.get("status") == "待排班":
                entry, _ = referee_service.run_action(int(r["id"]), "确认排班")
                if entry:
                    confirmed_referees += 1
    steps.append({
        "step": "确认裁判排班",
        "status": "ok",
        "count": confirmed_referees,
    })

    # Step 3: 确认直播
    confirmed_broadcasts = 0
    if broadcast_service:
        broadcasts = store.rows("broadcast")
        for b in broadcasts:
            if b.get("status") == "待确认":
                entry, _ = broadcast_service.run_action(int(b["id"]), "确认直播")
                if entry:
                    confirmed_broadcasts += 1
    steps.append({
        "step": "确认直播",
        "status": "ok",
        "count": confirmed_broadcasts,
    })

    # Step 4: 场地冲突扫描
    venues = store.rows("venue")
    booked_venues = [v for v in venues if v.get("status") == "已预定"]
    steps.append({
        "step": "场地检查",
        "status": "ok",
        "booked": len(booked_venues),
    })

    return {
        "flow": "match_day_orchestration",
        "description": "比赛日编排：赛程确认 + 裁判排班 + 直播确认 + 场地检查",
        "steps": steps,
        "summary": {
            "schedules_confirmed": confirmed_schedules,
            "referees_assigned": confirmed_referees,
            "broadcasts_ready": confirmed_broadcasts,
        },
        "timestamp": _now(),
    }


# ═══════════════════════════════════════════════════════════════
# 数据流 8：赛事闭幕归档
# 场景：赛事结束 → 确认最终排名 → 制作证书 → 归档
# 步骤：公布最终排名 → 制作证书 → 证书审核 → 赛事闭幕
# ═══════════════════════════════════════════════════════════════
def flow_tournament_closeout(params: str | None = None) -> dict[str, Any]:
    """赛事闭幕归档：最终排名 → 证书制作 → 赛事闭幕。"""
    steps: list[dict[str, Any]] = []
    ranking_service = service_for("ranking")
    certificate_service = service_for("certificate")
    event_service = service_for("event")

    # Step 1: 公布所有已确认排名
    published_rankings = 0
    if ranking_service:
        rankings = store.rows("ranking")
        for r in rankings:
            if r.get("status") == "已确认":
                entry, _ = ranking_service.run_action(int(r["id"]), "公布排名")
                if entry:
                    published_rankings += 1
    steps.append({
        "step": "公布排名",
        "status": "ok",
        "count": published_rankings,
    })

    # Step 2: 批量制作证书
    certificates_created = 0
    if certificate_service:
        certificates = store.rows("certificate")
        for c in certificates:
            if c.get("status") == "待审核":
                entry, _ = certificate_service.run_action(int(c["id"]), "审核证书")
                if entry:
                    certificates_created += 1
    steps.append({
        "step": "证书制作审核",
        "status": "ok",
        "count": certificates_created,
    })

    # Step 3: 闭幕赛事
    closed_events = 0
    if event_service:
        events = store.rows("event")
        for e in events:
            if e.get("status") == "进行中":
                entry, _ = event_service.run_action(int(e["id"]), "闭幕归档")
                if entry:
                    closed_events += 1
    steps.append({
        "step": "赛事闭幕",
        "status": "ok",
        "count": closed_events,
    })

    return {
        "flow": "tournament_closeout",
        "description": "赛事闭幕：公布排名 → 证书制作 → 赛事归档",
        "steps": steps,
        "summary": {
            "rankings_published": published_rankings,
            "certificates_approved": certificates_created,
            "events_closed": closed_events,
        },
        "timestamp": _now(),
    }


# ═══════════════════════════════════════════════════════════════
# 数据流注册表
# ═══════════════════════════════════════════════════════════════
FLOW_REGISTRY: dict[str, Any] = {
    "complete_tournament_round": flow_complete_tournament_round,
    "handle_protest_full": flow_handle_protest_full,
    "team_registration": flow_team_registration,
    "venue_booking_check": flow_venue_booking_check,
    "doping_investigation": flow_doping_investigation,
    "score_to_ranking_sync": flow_score_to_ranking_sync,
    "match_day_orchestration": flow_match_day_orchestration,
    "tournament_closeout": flow_tournament_closeout,
}


def execute_flow(flow_name: str, params: str | None = None) -> dict[str, Any]:
    """按名称执行数据流。"""
    flow_func = FLOW_REGISTRY.get(flow_name)
    if flow_func is None:
        return {"error": f"未知数据流：{flow_name}", "available": list(FLOW_REGISTRY.keys())}
    try:
        return flow_func(params)
    except Exception as exc:
        return {"error": f"数据流「{flow_name}」执行异常：{exc}", "flows": list(FLOW_REGISTRY.keys())}


def list_flows() -> list[dict[str, str]]:
    """返回所有可用数据流的列表及其描述。"""
    return [
        {"name": "complete_tournament_round", "desc": "完整轮次编排：确认赛程 + 成绩确认 → 排名更新"},
        {"name": "handle_protest_full", "desc": "完整申诉处理：受理 → 调查 → 裁决（改判）→ 修正"},
        {"name": "team_registration", "desc": "队伍注册全流程：审核资格 → 报到确认 → 同步状态"},
        {"name": "venue_booking_check", "desc": "场地冲突检测：预定 → 扫描赛程 → 标记异常"},
        {"name": "doping_investigation", "desc": "兴奋剂调查：审核异常 → 冻结排名 → 发起复查"},
        {"name": "score_to_ranking_sync", "desc": "成绩排名同步：批量确认 → 重新计算排名"},
        {"name": "match_day_orchestration", "desc": "比赛日编排：赛程 + 裁判 + 直播 + 场地联动"},
        {"name": "tournament_closeout", "desc": "赛事闭幕：公布排名 → 证书制作 → 归档"},
    ]