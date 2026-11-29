"""参赛队伍领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class TeamService(BaseModuleService):
    MODULE = "team"
    ENTITY = "队伍"
    OPERATION_TERM = "审核资格"
    LIST_FIELDS = ["队伍名称", "关联赛事", "队长姓名", "成员数量", "所属单位", "报名日期", "审核状态", "资格等级", "备注说明"]
    REQUIRED_FIELDS = ["队伍名称", "队长姓名", "成员数量"]
    STATUS_ORDER = ["草稿", "待审核", "资格通过", "已淘汰"]
    ACTION_RULES = {"审核资格": "资格通过", "退回补充": "草稿", "标记淘汰": "已淘汰"}
    NEGATIVE_ACTIONS = []

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry, message = super().run_action(entry_id, action)
        if entry is None:
            return entry, message
        # 列表展示的是「审核状态」字段，动作必须同步写回，避免状态列和资格记录脱节。
        entry["审核状态"] = entry.get("status", entry.get("审核状态", ""))
        return entry, message
