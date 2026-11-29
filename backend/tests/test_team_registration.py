"""队伍注册办理与报到资格回归测试。

覆盖这次缺陷的核心场景：
  - 注册流程没有队伍身份时给出提示/跳过回执，不能确认无关队伍的报到单；
  - 报到确认必须使用本队同一赛事的报名资格结果；
  - 补交报名与空查询并发时不能把空结果当跳过回执；
  - 跨赛事报到/补录被拦下；
  - 中断后重试能核对当次跳过的原因和已审核对象。
"""
from __future__ import annotations

import pytest

from app.services import service_for
from app.services import team_registration
from app.services.data_flow import flow_team_registration
from app.store import store


EVENT = "2026全国篮球锦标赛"


@pytest.fixture(autouse=True)
def _clean_orders():
    """每个用例从干净的注册单和种子状态开始。"""
    import copy

    snapshot = {name: copy.deepcopy(rows) for name, rows in store._tables.items()}
    store._tables[team_registration.ORDER_MODULE] = []
    yield
    store._tables.clear()
    store._tables.update(snapshot)


def _set_team_status(team_id: int, status: str) -> None:
    team = store.find("team", team_id)
    team["status"] = status
    team["审核状态"] = status


def _clear_pending_teams() -> None:
    for team in store.rows("team"):
        if team.get("status") == "待审核":
            _set_team_status(int(team["id"]), "资格通过")
    # 让乙队（东海龙队，报到单 4）成为唯一待审核队伍，再清掉。
    _set_team_status(4, "待审核")


def test_flow_without_identity_gives_hint_and_touches_nothing():
    before = {row["id"]: row["status"] for row in store.rows("team_checkin")}
    result = flow_team_registration()
    assert result["flow"] == "team_registration"
    assert result["summary"]["need_team_identity"] is True
    assert result["summary"]["skipped"] is False
    assert result["summary"]["checked_in"] is False
    assert [s["step"] for s in result["steps"]] == ["审核入口", "确认报到"]
    after = {row["id"]: row["status"] for row in store.rows("team_checkin")}
    assert before == after


def test_empty_registration_does_not_confirm_unrelated_checkin():
    _clear_pending_teams()
    _set_team_status(4, "待审核")
    # 清空待审队伍（含乙队 4），保留乙队待确认报到单。
    for team in store.rows("team"):
        if team.get("status") == "待审核":
            _set_team_status(int(team["id"]), "资格通过")

    result = flow_team_registration(f"赛事={EVENT};队伍=甲队")
    assert result["summary"]["skipped"] is True
    assert result["summary"]["checked_in"] is False
    assert result["summary"]["skip_receipt"]["team_name"] == "甲队"
    assert store.find("team_checkin", 4)["status"] == "待确认"


def test_checkin_confirmation_requires_same_event_same_team_qualification():
    _set_team_status(4, "待审核")
    service = service_for("team_checkin")
    entry, message = service.run_action(4, "确认报到")
    assert entry is None
    assert "尚未审核通过" in message
    assert store.find("team_checkin", 4)["status"] == "待确认"

    _set_team_status(4, "资格通过")
    entry, message = service.run_action(4, "确认报到")
    assert entry is not None
    assert store.find("team_checkin", 4)["status"] == "已报到"
    assert store.find("team", 4)["status"] == "资格通过"


def test_cross_event_checkin_is_blocked():
    checkin_service = service_for("team_checkin")
    checkin, missing = checkin_service.create_entry({
        "队伍名称": "西部狼队",
        "关联赛事": "2026武术锦标赛",
        "报到日期": "2026-10-10",
        "报到人员": "西部狼队 10人",
    })
    assert checkin is not None, missing
    entry, message = checkin_service.run_action(int(checkin["id"]), "确认报到")
    assert entry is None
    assert "跨赛事" in message
    assert store.find("team_checkin", int(checkin["id"]))["status"] == "草稿"


def test_supplement_can_continue_current_order():
    _clear_pending_teams()
    order, _ = team_registration.create_order({
        "赛事": EVENT, "队伍名称": "甲队", "领队": "甲领队"})
    preview = team_registration.qualification_preview(order)
    assert preview["pending_team_ids"] == []

    view, message, replayed = team_registration.supplement_order(
        order["id"], {"队长姓名": "甲队长", "成员数量": 6}, "REQ-JIA-1")
    assert replayed is False
    assert view["can_continue_current"] is True
    assert view["skip_receipt"] is None
    assert "补交报名已登记" in message

    processed, _ = team_registration.process_order(order["id"], "REQ-JIA-1")
    assert processed["audited_team_ids"]
    audited_team = store.find("team", processed["audited_team_ids"][0])
    assert audited_team["队伍名称"] == "甲队"
    assert audited_team["关联赛事"] == EVENT
    assert audited_team["status"] == "资格通过"
    # 乙队报到单不受影响
    assert store.find("team_checkin", 4)["status"] == "待确认"


def test_empty_query_and_same_request_supplement_do_not_conflict():
    _clear_pending_teams()
    order, _ = team_registration.create_order({
        "赛事": EVENT, "队伍名称": "甲队", "领队": "甲领队"})
    team_registration.supplement_order(
        order["id"], {"队长姓名": "甲队长", "成员数量": 6}, "REQ-JIA-2")

    # 同一请求再来一次补录：幂等，不重复建报名记录。
    replay_view, replay_message, replayed = team_registration.supplement_order(
        order["id"], {"队长姓名": "甲队长", "成员数量": 6}, "REQ-JIA-2")
    assert replayed is True
    assert len(replay_view["supplements"]) == 1
    assert len([t for t in store.rows("team") if t.get("队伍名称") == "甲队"]) == 1

    # 空查询之后带着同一请求号办理：不能出跳过回执。
    view, _ = team_registration.process_order(order["id"], "REQ-JIA-2")
    assert view["skip_receipt"] is None
    assert view["audited_team_ids"]


def test_supplement_after_skip_receipt_needs_new_order():
    _clear_pending_teams()
    order, _ = team_registration.create_order({
        "赛事": EVENT, "队伍名称": "甲队", "领队": "甲领队"})
    view, _ = team_registration.process_order(order["id"])
    assert view["skip_receipt"] is not None
    assert view["need_new_order"] is True
    assert view["can_continue_current"] is False

    after, message, _ = team_registration.supplement_order(
        order["id"], {"队长姓名": "甲队长", "成员数量": 6}, "REQ-JIA-3")
    assert "另开注册单" in message
    assert after["skip_receipt"] is not None
    assert after["supplements"] == []

    # 补录到另一张新注册单才能继续。
    fresh, _ = team_registration.create_order({
        "赛事": EVENT, "队伍名称": "甲队", "领队": "甲领队"})
    fresh_view, _, _ = team_registration.supplement_order(
        fresh["id"], {"队长姓名": "甲队长", "成员数量": 6}, "REQ-JIA-4")
    assert fresh_view["can_continue_current"] is True


def test_supplement_rejects_cross_event_and_other_team():
    _clear_pending_teams()
    order, _ = team_registration.create_order({"赛事": EVENT, "队伍名称": "甲队"})
    view, message, _ = team_registration.supplement_order(
        order["id"], {"赛事": "2026武术锦标赛", "队伍名称": "甲队"}, "REQ-X")
    assert "跨赛事" in message
    assert view["supplements"] == []

    view, message, _ = team_registration.supplement_order(
        order["id"], {"赛事": EVENT, "队伍名称": "乙队"}, "REQ-Y")
    assert "不一致" in message
    assert view["supplements"] == []


def test_retry_after_interruption_records_skip_reason_and_audited_objects():
    _clear_pending_teams()
    team_service = service_for("team")
    jia, missing = team_service.create_entry({
        "队伍名称": "甲队", "关联赛事": EVENT,
        "队长姓名": "甲队长", "成员数量": 6,
    })
    assert jia is not None, missing
    jia["status"] = "待审核"
    jia["审核状态"] = "待审核"
    order, _ = team_registration.create_order({
        "赛事": EVENT, "队伍名称": "甲队", "领队": "甲领队"})

    first, _ = team_registration.process_order(order["id"])
    assert first["audited_team_ids"] == [jia["id"]]
    assert first["runs"][-1]["audited_team_ids"] == [jia["id"]]
    # 已审核但没有甲队自己的待确认报到单：不能碰乙队的报到单。
    assert store.find("team_checkin", 4)["status"] == "待确认"

    # 模拟审核与报到之间中断，重新进入重试：能核对当次已审核对象。
    second, _ = team_registration.process_order(order["id"])
    assert second["audited_team_ids"] == [jia["id"]]
    assert len(second["runs"]) == 2
    assert second["runs"][0]["run_id"] != second["runs"][1]["run_id"]


def test_skip_receipt_records_reason_for_retry():
    _clear_pending_teams()
    order, _ = team_registration.create_order({"赛事": EVENT, "队伍名称": "甲队"})
    first, _ = team_registration.process_order(order["id"])
    assert first["skip_receipt"]["reason"]

    # 再次办理不会重复确认其他队伍的报到单，并明确说明已跳过。
    second, message = team_registration.process_order(order["id"])
    assert "跳过回执" in message
    assert second["skip_receipt"]["receipt_id"] == first["skip_receipt"]["receipt_id"]
    assert store.find("team_checkin", 4)["status"] == "待确认"


def test_lookup_tells_continue_or_new_order():
    _clear_pending_teams()
    skipped_order, _ = team_registration.create_order({"赛事": EVENT, "队伍名称": "甲队"})
    team_registration.process_order(skipped_order["id"])
    latest = team_registration.lookup_orders(event=EVENT, team_name="甲队")[-1]
    assert latest["need_new_order"] is True
    assert latest["can_continue_current"] is False

    fresh, _ = team_registration.create_order({"赛事": EVENT, "队伍名称": "甲队"})
    team_registration.supplement_order(fresh["id"], {"队长姓名": "甲队长", "成员数量": 6}, "REQ-L")
    latest = team_registration.lookup_orders(event=EVENT, team_name="甲队")[-1]
    assert latest["can_continue_current"] is True
    assert latest["need_new_order"] is False


def test_full_registration_confirms_only_matching_team_checkin():
    _clear_pending_teams()
    checkin_service = service_for("team_checkin")
    checkin, _ = checkin_service.create_entry({
        "队伍名称": "甲队",
        "关联赛事": EVENT,
        "报到日期": "2026-10-10",
        "报到人员": "甲队 6人",
    })
    # 报到单登记后先进入待确认，才会被注册流程处理。
    checkin_service.run_action(int(checkin["id"]), "调整住宿")
    assert checkin["status"] == "待确认"
    order, _ = team_registration.create_order({"赛事": EVENT, "队伍名称": "甲队", "领队": "甲领队"})
    team_registration.supplement_order(order["id"], {"队长姓名": "甲队长", "成员数量": 6}, "REQ-FULL")

    result = flow_team_registration(f"赛事={EVENT};队伍=甲队")
    assert result["summary"]["checked_in"] is True
    assert result["summary"]["team_name"] == "甲队"
    # 乙队的待确认报到单不受影响
    assert store.find("team_checkin", 4)["status"] == "待确认"
    jia_checkins = [
        row for row in store.rows("team_checkin")
        if row.get("队伍名称") == "甲队"
    ]
    assert [row["status"] for row in jia_checkins] == ["已报到"]
