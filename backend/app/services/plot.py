"""地块台账领域服务：面积核定请求关联待认领亩产凭据。

- 「受理核定」：地块方受理面积核定，登记受理方与回执期限，地块进入待确认；
- 「回执回填」：审批回执到达，地块面积确认，回到已确认，随后可在凭据模块执行认领并补刊年报。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class PlotService(BaseModuleService):
    MODULE = "plot"
    ENTITY = "种植地块"
    OPERATION_TERM = "登记地块"
    ACTION_HOLD = None
    LIST_FIELDS = ["地块编号", "面积亩数", "土壤类型", "灌溉方式", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["地块编号", "面积亩数", "土壤类型"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "登记地块": "已确认",
        "提交确认": "待确认",
        "受理核定": "待确认",
        "回执回填": "已确认",
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def run_action(
        self,
        entry_id: int,
        action: str,
        payload: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            return self._run_plot_action(entry_id, action, payload or {})

    def _run_plot_action(
        self, entry_id: int, action: str, payload: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action == "受理核定":
            if entry.get("status") == "已确认":
                return None, f"地块 {entry.get('登记编号')} 面积已确认，无需再受理核定"
            entry["受理情况"] = "已受理"
            entry["受理方"] = str(payload.get("受理方") or entry.get("受理方") or "地块方受理窗口")
            entry["受理时间"] = date.today().isoformat()
            entry["回执期限"] = str(payload.get("回执期限") or entry.get("回执期限") or "")
            entry["关联凭据"] = str(payload.get("关联凭据") or entry.get("关联凭据") or "")
            entry["status"] = "待确认"
            entry["pending"] = True
            entry["abnormal"] = False
            self._sync_voucher(entry)
            return entry, (
                f"地块 {entry['登记编号']} 面积核定已由 {entry['受理方']} 受理，"
                f"回执期限 {entry['回执期限'] or '待告知'}"
            )

        if action == "回执回填":
            # 回执必须显式带回实际核定面积，不静默沿用登记原值
            area = str(payload.get("面积亩数") or "").strip()
            if not area:
                return None, "回执必须带核定面积亩数，否则亩产仍无法计算"
            try:
                area_value = float(area)
            except ValueError:
                return None, f"面积亩数 {area} 不是合法数值"
            if area_value <= 0:
                return None, "核定面积必须大于 0"
            entry["面积亩数"] = f"{area_value:g}"
            entry["受理情况"] = "已回执"
            entry["status"] = "已确认"
            entry["pending"] = False
            entry["abnormal"] = False
            self._sync_voucher(entry)
            return entry, (
                f"地块 {entry['登记编号']} 审批回执已回填，核定面积 {entry['面积亩数']} 亩，"
                "可到待认领亩产凭据执行「认领亩产」并补刊原年报"
            )

        # 其余动作沿用基类通用流转
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    def _sync_voucher(self, entry: dict[str, Any]) -> None:
        """把地块受理/回执结果回写到关联的待认领凭据，供合作社查看由谁受理、何时办完。"""
        plot_id = entry.get("登记编号")
        with store.cross_edit("yield_voucher") as voucher_rows:
            for voucher in voucher_rows:
                if voucher.get("关联地块") != plot_id or voucher.get("status") == "已认领":
                    continue
                voucher["受理情况"] = entry.get("受理情况", voucher.get("受理情况"))
                voucher["受理方"] = entry.get("受理方", voucher.get("受理方"))
                voucher["受理时间"] = entry.get("受理时间", voucher.get("受理时间"))
                voucher["回执期限"] = entry.get("回执期限", voucher.get("回执期限"))
                if entry.get("status") == "已确认":
                    voucher["面积亩数"] = entry.get("面积亩数", voucher.get("面积亩数"))
