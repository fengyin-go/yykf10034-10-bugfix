"""报名资格判定：队伍报到、注册流程和跨模块联动共用同一套规则。

规则要点：
  - 队伍名称必须精确匹配（不再用空字符串或子串模糊匹配）；
  - 报到单登记了赛事时，资格必须来自同一赛事、同一队伍；
  - 只有审核状态为「资格通过」的报名资格才能确认报到；
  - 跨赛事、缺少赛事归属、资格未审核都给出可读的拦截原因。
"""
from __future__ import annotations

from typing import Any

from app.store import store

QUALIFIED = "资格通过"
PENDING = "待审核"


def normalize(value: Any) -> str:
    """统一比较用的字符串：去空格、忽略大小写。"""
    return str(value or "").strip().casefold()


def team_status(team: dict[str, Any]) -> str:
    """队伍审核状态以 status 为准，兼容历史数据里的「审核状态」。"""
    return str(team.get("status") or team.get("审核状态") or "").strip()


def named_teams(team_name: str) -> list[dict[str, Any]]:
    """按队伍名称精确查找报名记录。空名称不匹配任何队伍。"""
    key = normalize(team_name)
    if not key:
        return []
    return [
        team for team in store.rows("team")
        if normalize(team.get("队伍名称")) == key
    ]


def find_teams(team_name: str, event: str | None = None) -> list[dict[str, Any]]:
    """按队伍名称查找；给出赛事时只返回同一赛事的报名记录。"""
    teams = named_teams(team_name)
    event_key = normalize(event)
    if not event_key:
        return teams
    return [team for team in teams if normalize(team.get("关联赛事")) == event_key]


def _result(
    *,
    qualified: bool,
    label: str,
    message: str,
    team: dict[str, Any] | None = None,
    event: str = "",
) -> dict[str, Any]:
    return {
        "ok": qualified,
        "qualified": qualified,
        "label": label,
        "message": message,
        "team": team,
        "team_id": int(team["id"]) if team and team.get("id") is not None else None,
        "team_event": str(team.get("关联赛事") or "") if team else "",
        "event": event,
    }


def qualification_for(team_name: str, event: str | None = None) -> dict[str, Any]:
    """判定某个队伍在某项赛事下是否具备可确认报到的资格。"""
    name = str(team_name or "").strip()
    event = str(event or "").strip()
    if not name:
        return _result(
            qualified=False,
            label="缺少队伍",
            message="报到单缺少队伍名称，无法核对报名资格",
            event=event,
        )

    named = named_teams(name)
    if not named:
        return _result(
            qualified=False,
            label="无报名资格",
            message=f"未找到队伍「{name}」的报名资格记录，不能确认报到",
            event=event,
        )

    if event:
        same_event = [
            team for team in named
            if normalize(team.get("关联赛事")) == normalize(event)
        ]
        other_event = [
            team for team in named
            if str(team.get("关联赛事") or "").strip()
            and normalize(team.get("关联赛事")) != normalize(event)
        ]
        if not same_event:
            if other_event:
                events = "、".join(sorted({str(team.get("关联赛事")) for team in other_event}))
                return _result(
                    qualified=False,
                    label="跨赛事",
                    message=(
                        f"跨赛事报到：报到单赛事「{event}」与队伍「{name}」的报名资格赛事"
                        f"「{events}」不一致，已拦下"
                    ),
                    team=other_event[0],
                    event=event,
                )
            return _result(
                qualified=False,
                label="缺少赛事归属",
                message=(
                    f"队伍「{name}」的报名资格未登记赛事归属，"
                    f"无法核对赛事「{event}」的报到"
                ),
                team=named[0],
                event=event,
            )

        passed = [team for team in same_event if team_status(team) == QUALIFIED]
        if passed:
            return _result(
                qualified=True,
                label=QUALIFIED,
                message=f"队伍「{name}」在赛事「{event}」的报名资格已通过，可以确认报到",
                team=passed[0],
                event=event,
            )
        current = "、".join(sorted({team_status(team) or "未审核" for team in same_event}))
        return _result(
            qualified=False,
            label=current or "未审核",
            message=(
                f"队伍「{name}」在赛事「{event}」的报名资格尚未审核通过"
                f"（当前：{current or '未审核'}），不能确认报到"
            ),
            team=same_event[0],
            event=event,
        )

    # 报到单没有登记赛事时保留旧数据的兼容路径：只能按队伍精确匹配，
    # 并且必须至少有一条资格通过的报名记录。
    passed = [team for team in named if team_status(team) == QUALIFIED]
    if passed:
        return _result(
            qualified=True,
            label=QUALIFIED,
            message=f"队伍「{name}」报名资格已通过，可以确认报到",
            team=passed[0],
            event="",
        )
    current = "、".join(sorted({team_status(team) or "未审核" for team in named}))
    return _result(
        qualified=False,
        label=current or "未审核",
        message=(
            f"队伍「{name}」的报名资格尚未审核通过"
            f"（当前：{current or '未审核'}），不能确认报到"
        ),
        team=named[0],
        event="",
    )


def evaluate_checkin_qualification(checkin: dict[str, Any]) -> dict[str, Any]:
    """按报到单自身的赛事、队伍核对报名资格。"""
    return qualification_for(
        str(checkin.get("队伍名称") or ""),
        str(checkin.get("关联赛事") or ""),
    )


def find_pending_qualifications(event: str, team_name: str) -> list[dict[str, Any]]:
    """注册流程的审核入口：只找同赛事、同队伍、待审核的报名记录。"""
    return [
        team for team in find_teams(team_name, event)
        if team_status(team) == PENDING
    ]


def find_passed_qualifications(event: str, team_name: str) -> list[dict[str, Any]]:
    """已审核通过的报名资格（用于中断后重试，避免重复审核）。"""
    return [
        team for team in find_teams(team_name, event)
        if team_status(team) == QUALIFIED
    ]
