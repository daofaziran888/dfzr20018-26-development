"""待认领亩产凭据领域服务。

承接「有确认采收重量、但地块面积尚未确认」的挂起凭据：
- 凭据按 (关联采收批次, 关联地块) 幂等，重复登记/重复认领不会重算出第二份重量；
- 凭据从原采收批次认领，认领时只读取一次采收重量，不新增总产量；
- 地块台账的面积核定请求与凭据关联，地块回传审核结果后由「认领亩产」动作进入原年报申请的补刊。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class YieldVoucherService(BaseModuleService):
    MODULE = "yield_voucher"
    ENTITY = "待认领亩产凭据"
    OPERATION_TERM = "登记凭据"
    LIST_FIELDS = [
        "凭据编号", "统计年度", "关联采收批次", "关联地块", "关联年报",
        "采收重量公斤", "面积亩数", "亩产状态", "受理情况", "受理方",
        "受理时间", "回执期限", "认领批次", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["凭据编号", "统计年度", "关联采收批次", "关联地块", "采收重量公斤"]
    STATUS_ORDER = ["待认领", "已认领", "已撤回"]
    ACTION_RULES = {"登记凭据": "待认领", "认领亩产": "已认领", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
    ACTION_HOLD = None

    def _validate_entry(self, values: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        harvest_id = values.get("关联采收批次")
        plot_id = values.get("关联地块")
        harvest = plot = None
        if harvest_id:
            harvest = store.find_by_field("harvest", "登记编号", harvest_id)
            if harvest is None:
                errors.append(f"采收批次 {harvest_id} 不存在")
        if plot_id:
            plot = store.find_by_field("plot", "登记编号", plot_id)
            if plot is None:
                errors.append(f"地块 {plot_id} 不存在")
        if harvest is not None and plot is not None and harvest.get("关联地块") != plot_id:
            errors.append(
                f"采收 {harvest_id} 归属地块为 {harvest.get('关联地块')}，与凭据地块 {plot_id} 不一致，"
                "亩产凭据必须从原采收认领"
            )
        # 同一采收+地块只允许存在一份未撤回凭据，保证幂等
        if harvest_id and plot_id:
            duplicate = next(
                (row for row in store.rows(self.MODULE)
                 if row.get("关联采收批次") == harvest_id
                 and row.get("关联地块") == plot_id
                 and row.get("status") != "已撤回"),
                None,
            )
            if duplicate is not None:
                errors.append(
                    f"采收 {harvest_id} 与地块 {plot_id} 的待认领凭据已存在（{duplicate.get('凭据编号')}），"
                    "重复登记不会再生成一份"
                )
        return errors

    def _validate_action(self, entry: dict[str, Any], action: str) -> str | None:
        if action == "认领亩产":
            if entry.get("status") == "已认领":
                return (
                    f"凭据 {entry.get('凭据编号')} 已认领（认领批次 {entry.get('认领批次') or '未记录'}），"
                    "重复确认不会重算第二份重量"
                )
            plot_id = entry.get("关联地块")
            plot = store.find_by_field("plot", "登记编号", plot_id) if plot_id else None
            if plot is None:
                return f"关联地块 {plot_id} 不存在，无法认领"
            if plot.get("status") != "已确认":
                return (
                    f"地块 {plot_id} 面积核定状态为 {plot.get('status')}，"
                    f"受理情况：{entry.get('受理情况') or '未受理'}，需收到审批回执后才能认领"
                )
            area = str(plot.get("面积亩数") or "").strip()
            if not area:
                return f"地块 {plot_id} 缺少已确认面积亩数，亩产仍不可计算"
            harvest = store.find_by_field("harvest", "登记编号", entry.get("关联采收批次"))
            if harvest is None or harvest.get("status") != "已确认":
                return (
                    f"原采收批次 {entry.get('关联采收批次')} 不存在或未确认，"
                    "凭据只能从已确认的原采收认领"
                )
        return None

    def _run_action(
        self, entry_id: int, action: str, payload: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        action_error = self._validate_action(entry, action)
        if action_error:
            return None, action_error

        if action == "认领亩产":
            plot = store.find_by_field("plot", "登记编号", entry["关联地块"])
            harvest = store.find_by_field("harvest", "登记编号", entry["关联采收批次"])
            area = float(str(plot.get("面积亩数")).strip())
            # 重量只从原采收读取一次，不新增采收、不重复计入总产量
            weight = float(str(harvest.get("鲜重公斤")).strip())
            claim_batch = str((payload or {}).get("认领批次") or f"CLAIM-{date.today().isoformat()}")
            entry["status"] = "已认领"
            entry["pending"] = False
            entry["abnormal"] = False
            entry["亩产状态"] = "可计算"
            entry["面积亩数"] = f"{area:g}"
            entry["受理情况"] = plot.get("受理情况") or entry.get("受理情况") or "已回执"
            entry["认领批次"] = claim_batch
            entry["认领时间"] = date.today().isoformat()
            entry["认领平均亩产"] = f"{weight / area:.1f}kg/亩"
            return entry, (
                f"凭据 {entry['凭据编号']} 已从原采收 {entry['关联采收批次']} 认领一次："
                f"{weight:g}kg ÷ {area:g}亩 = {entry['认领平均亩产']}，可到原年报执行「补刊亩产」"
            )

        target = self.ACTION_RULES[action]
        entry["status"] = target
        entry["pending"] = target not in ("已认领", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    def ensure_voucher(
        self,
        *,
        harvest_id: str,
        plot_id: str,
        year: str,
        annual_id: str,
        remark: str = "",
    ) -> dict[str, Any]:
        """幂等取得凭据：已存在未撤回凭据时直接返回，不重复创建。"""
        active = store.active.get()
        in_foreign_tx = active is not None and active[1] != self.MODULE
        existing = next(
            (row for row in store.rows(self.MODULE)
             if row.get("关联采收批次") == harvest_id
             and row.get("关联地块") == plot_id
             and row.get("status") != "已撤回"),
            None,
        )
        if existing is not None:
            if annual_id and not existing.get("关联年报"):
                if in_foreign_tx:
                    # 外部模块事务中：只读快照的改动不落库，需走跨模块事务回填
                    with store.cross_edit(self.MODULE) as voucher_rows:
                        for row in voucher_rows:
                            if row.get("id") == existing.get("id"):
                                row["关联年报"] = annual_id
                    existing["关联年报"] = annual_id
                else:
                    existing["关联年报"] = annual_id
            return existing

        harvest = store.find_by_field("harvest", "登记编号", harvest_id)
        plot = store.find_by_field("plot", "登记编号", plot_id)
        payload = {
            "凭据编号": "",  # 由本方法统一编号
            "登记编号": "",
            "统计年度": year,
            "关联采收批次": harvest_id,
            "关联地块": plot_id,
            "关联年报": annual_id,
            "采收重量公斤": str(harvest.get("鲜重公斤", "")) if harvest else "",
            "面积亩数": str(plot.get("面积亩数", "")) if plot else "",
            "亩产状态": "待认领",
            "受理情况": (plot.get("受理情况") if plot else "") or "未受理",
            "受理方": plot.get("受理方", "") if plot else "",
            "受理时间": plot.get("受理时间", "") if plot else "",
            "回执期限": plot.get("回执期限", "") if plot else "",
            "认领批次": "",
            "负责人": harvest.get("负责人", "") if harvest else "",
            "生效版本": "V1.0",
            "备注说明": remark or "面积缺项挂起：待地块面积核定回执后从原采收认领",
        }

        if in_foreign_tx:
            # 在年报等其他模块事务中被调用：走跨模块事务，保证凭据真正落库
            with store.cross_edit(self.MODULE) as voucher_rows:
                next_id = max((int(row.get("id", 0)) for row in voucher_rows), default=0) + 1
                voucher_no = f"YV-{year}-{next_id:03d}"
                entry = {"id": next_id, "status": "待认领", "pending": True,
                         "abnormal": False, "凭据编号": voucher_no,
                         "登记编号": voucher_no, **payload}
                voucher_rows.append(entry)
            return entry

        rows = store.rows(self.MODULE)
        next_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        voucher_no = f"YV-{year}-{next_id:03d}"
        entry = {"id": next_id, "status": "待认领", "pending": True,
                 "abnormal": False, "凭据编号": voucher_no,
                 "登记编号": voucher_no, **payload}
        rows.append(entry)
        return entry
