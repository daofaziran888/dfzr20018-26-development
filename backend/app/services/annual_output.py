"""产量年报领域服务：总产量与平均亩产分开办理。

规则：
- 只有确属本统计年度且「已确认」的采收重量可进总产量；无采收与有采收未归属面积不能显示成同一状态。
- 平均亩产同时核对采收归属（采收已确认、关联地块一致）与已确认面积：
  * 采收与面积都确认 -> 可计算，给出数值；
  * 有采收重量但面积缺项/未回执 -> 「待认领」空态，说明原因，不借用其他地块面积，并挂待认领亩产凭据；
  * 无采收 -> 「无采收」，与待认领区分；亩产真实为零（重量为零）才显示零。
- 发布时固化逐地口径快照，已发布轮次可逐地核回；
- 地块回传审核结果、凭据认领后，通过「补刊亩产」进入原申请，不重算、不重复计入总产量。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app.services.base import BaseModuleService
from app.services.yield_voucher import YieldVoucherService
from app.store import store

# 亩产口径三态：可计算 / 待认领（有重量、面积缺项的空态）/ 无采收
YIELD_COMPUTABLE = "可计算"
YIELD_PENDING = "待认领"
YIELD_NO_HARVEST = "无采收"


class AnnualOutputService(BaseModuleService):
    MODULE = "annual_output"
    ENTITY = "年报统计"
    OPERATION_TERM = "生成年报"
    LIST_FIELDS = [
        "统计年度", "总产量公斤", "平均亩产", "已核亩产", "待认领重量公斤",
        "主要品种", "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["统计年度"]
    STATUS_ORDER = ["草稿", "待确认", "已发布", "已撤回"]
    ACTION_RULES = {
        "生成年报": "草稿",
        "提交确认": "待确认",
        "发布年报": "已发布",
        "补刊亩产": "已发布",
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]
    ACTION_HOLD = None

    # ------------------------------------------------------------------ 口径计算
    @staticmethod
    def _confirmed_year_harvests(
        year: str, harvest_ids: list[str] | None = None
    ) -> list[dict[str, Any]]:
        """确属本年且已确认的采收批次，是总产量与亩产的唯一重量来源。

        harvest_ids 给定时只保留本轮年报覆盖的采收（轮次级年报），否则为全年口径。
        """
        rows = [
            row for row in store.rows("harvest")
            if row.get("status") == "已确认"
            and str(row.get("采收日期", "")).startswith(str(year))
        ]
        if harvest_ids is not None:
            scope = set(harvest_ids)
            rows = [row for row in rows if str(row.get("登记编号", "")) in scope]
        return rows

    @staticmethod
    def _to_float(value: Any) -> float | None:
        try:
            text = str(value).strip()
            return float(text) if text else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _scope(values: dict[str, Any], field: str) -> list[str]:
        """兼容列表与逗号字符串两种覆盖范围入参。"""
        raw = values.get(field) or []
        if isinstance(raw, str):
            raw = [part.strip() for part in raw.split(",")]
        return [str(item).strip() for item in raw if str(item).strip()]

    def build_plot_breakdown(
        self,
        year: str,
        annual_no: str,
        harvest_ids: list[str] | None = None,
        plot_ids: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        """逐地核对采收归属与已确认面积，生成亩产口径明细，并为缺面积项挂凭据。"""
        breakdown: list[dict[str, Any]] = []
        harvests = self._confirmed_year_harvests(year, harvest_ids)
        seen_plots: set[str] = set()

        for harvest in harvests:
            plot_id = str(harvest.get("关联地块") or "")
            seen_plots.add(plot_id)
            weight = self._to_float(harvest.get("鲜重公斤")) or 0.0
            plot = store.find_by_field("plot", "登记编号", plot_id) if plot_id else None
            area = self._to_float(plot.get("面积亩数")) if plot else None
            base = {
                "地块编号": plot_id or "未归属地块",
                "采收批次": harvest.get("登记编号", ""),
                "采收重量公斤": weight,
                "面积亩数": area,
            }
            if plot is not None and plot.get("status") == "已确认" and area and area > 0:
                avg = weight / area
                if weight == 0:
                    yield_text = "0.0kg/亩（本年无采收重量，均值真实为零）"
                else:
                    yield_text = f"{avg:.1f}kg/亩"
                breakdown.append({
                    **base,
                    "亩产状态": YIELD_COMPUTABLE,
                    "平均亩产": yield_text,
                    "说明": "采收归属与已确认面积均核对通过",
                })
            else:
                # 有确认采收、但面积缺项/未回执或采收未归属：保留重量，给可继续处理的空态，
                # 不借用其他地块面积；只有能落到具体地块时才挂待认领凭据
                voucher_no = ""
                if not plot_id:
                    reason = "采收尚未归属地块，无法核对面积，需先完成采收归属"
                else:
                    reason = "地块面积亩数缺项" if not area else (
                        f"地块 {plot_id} 核定状态为 {plot.get('status') if plot else '地块不存在'}，"
                        "审批回执未报"
                    )
                    voucher = self._voucher_service().ensure_voucher(
                        harvest_id=str(harvest.get("登记编号", "")),
                        plot_id=plot_id,
                        year=str(year),
                        annual_id=annual_no,
                    )
                    voucher_no = voucher.get("凭据编号", "")
                item = {
                    **base,
                    "亩产状态": YIELD_PENDING,
                    "平均亩产": None,
                    "说明": f"采收 {weight:g}kg 已确认，但{reason}；"
                            "待归属与面积核定回执后认领，不借用其他地块面积",
                }
                if voucher_no:
                    item["凭据编号"] = voucher_no
                breakdown.append(item)

        # 已确认地块中本轮范围里完全没有采收的，单列「无采收」，与待认领区分
        plot_scope = set(plot_ids) if plot_ids is not None else None
        for plot in store.rows("plot"):
            plot_id = str(plot.get("登记编号") or "")
            if plot_scope is not None and plot_id not in plot_scope:
                continue
            if plot_id in seen_plots or plot.get("status") != "已确认":
                continue
            breakdown.append({
                "地块编号": plot_id,
                "采收批次": "",
                "采收重量公斤": 0.0,
                "面积亩数": self._to_float(plot.get("面积亩数")),
                "亩产状态": YIELD_NO_HARVEST,
                "平均亩产": None,
                "说明": "该地块本轮无已确认采收，不参与总产量与亩产均值计算",
            })
        return breakdown

    @staticmethod
    def _voucher_service() -> YieldVoucherService:
        from app.services import service_for
        return service_for("yield_voucher")  # type: ignore[return-value]

    def summarize(
        self,
        year: str,
        annual_no: str = "",
        harvest_ids: list[str] | None = None,
        plot_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """按当前数据汇总一轮年报口径（不落库），供登记与补刊复用。"""
        breakdown = self.build_plot_breakdown(year, annual_no, harvest_ids, plot_ids)
        total_weight = sum(item["采收重量公斤"] for item in breakdown)
        computable = [item for item in breakdown if item["亩产状态"] == YIELD_COMPUTABLE]
        pending = [item for item in breakdown if item["亩产状态"] == YIELD_PENDING]
        pending_weight = sum(item["采收重量公斤"] for item in pending)
        confirmed_area = sum(item["面积亩数"] or 0 for item in computable)
        confirmed_weight = sum(item["采收重量公斤"] for item in computable)

        if computable:
            confirmed_avg = confirmed_weight / confirmed_area if confirmed_area > 0 else 0.0
            confirmed_yield = (
                "；".join(
                    f"{item['地块编号']}：{item['平均亩产']}" for item in computable
                )
                + f"（已核口径合计 {confirmed_weight:g}kg ÷ {confirmed_area:g}亩 = "
                f"{confirmed_avg:.1f}kg/亩）"
            )
        else:
            confirmed_avg = 0.0
            confirmed_yield = "暂无可计算亩产（没有同时具备确认采收与确认面积的地块）"

        if pending:
            avg_field = (
                f"待认领（{len(pending)}项亩产未核清，共 {pending_weight:g}kg；"
                "详见亩产口径明细，不能与零均值混同）"
            )
        elif computable:
            avg_field = f"{confirmed_avg:.1f}kg/亩"
        else:
            avg_field = "无法计算（本轮无同时具备确认采收与确认面积的地块）"

        varieties = sorted({
            str(seed.get("品种名称") or "").strip()
            for harvest in self._confirmed_year_harvests(year, harvest_ids)
            for seed in [store.find_by_field("seed_source", "登记编号", harvest.get("种源编号", ""))]
            if seed and seed.get("品种名称")
        })
        return {
            "统计年度": str(year),
            "总产量公斤": f"{total_weight:g}",
            "平均亩产": avg_field,
            "已核亩产": confirmed_yield,
            "待认领重量公斤": f"{pending_weight:g}",
            "主要品种": "、".join(varieties[:3]) if varieties else "未指定",
            "亩产口径明细": breakdown,
        }

    # ------------------------------------------------------------------ 登记/动作
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit(self.MODULE):
            return self._create_annual(values)

    def _create_annual(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        year = str(values.get("统计年度") or "").strip()
        if not year:
            return None, ["统计年度"]

        # 跨模块引用存在性校验沿用统一规则
        ref_errors = store.validate_cross_ref(self.MODULE, values)
        if ref_errors:
            return None, [f"跨模块引用校验失败: {'; '.join(ref_errors)}"]

        harvest_ids = self._scope(values, "覆盖采收批次")
        plot_ids = self._scope(values, "覆盖地块")
        unknown = [hid for hid in harvest_ids
                   if store.find_by_field("harvest", "登记编号", hid) is None]
        if unknown:
            return None, [f"覆盖采收批次不存在：{'、'.join(unknown)}"]

        rows = store.rows(self.MODULE)
        entry_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        annual_no = str(values.get("登记编号") or f"ANNU-{year}-{entry_id:03d}")
        summary = self.summarize(year, annual_no, harvest_ids or None, plot_ids or None)

        entry: dict[str, Any] = {
            "id": entry_id,
            "status": self.STATUS_ORDER[0],
            "pending": True,
            "abnormal": False,
            "登记编号": annual_no,
            "负责人": values.get("负责人") or "统计员",
            "生效版本": values.get("生效版本") or "V1.0",
            "备注说明": values.get("备注说明") or "",
            "关联采收批次": values.get("关联采收批次", ""),
            "关联地块": values.get("关联地块", ""),
            "覆盖采收批次": harvest_ids,
            "覆盖地块": plot_ids,
            "发布版本": "",
            "发布时间": "",
            "补刊记录": [],
            **summary,
        }
        rows.append(entry)
        # 登记后回填凭据上的关联年报编号（凭据属于另一模块，需跨模块事务写入）
        voucher_ids = [item["凭据编号"] for item in entry["亩产口径明细"] if item.get("凭据编号")]
        if voucher_ids:
            with store.cross_edit("yield_voucher") as voucher_rows:
                for voucher in voucher_rows:
                    if voucher.get("凭据编号") in voucher_ids and not voucher.get("关联年报"):
                        voucher["关联年报"] = annual_no
        return entry, []

    def _validate_action(self, entry: dict[str, Any], action: str) -> str | None:
        if action == "发布年报":
            if entry.get("status") not in ("草稿", "待确认"):
                return f"年报 {entry.get('登记编号')} 当前状态为 {entry.get('status')}，不可重复发布"
            if not entry.get("总产量公斤") or float(entry.get("总产量公斤") or 0) <= 0:
                return "本年没有已确认采收重量，总产量为空，不能发布"
        if action == "补刊亩产":
            if entry.get("status") != "已发布":
                return f"年报 {entry.get('登记编号')} 尚未发布，无补刊对象"
        return None

    def _run_action(
        self, entry_id: int, action: str, payload: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        action_error = self._validate_action(entry, action)
        if action_error:
            return None, action_error

        if action == "发布年报":
            return self._publish(entry)
        if action == "补刊亩产":
            return self._supplement(entry)

        entry["status"] = target
        entry["pending"] = target not in ("已发布", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    @staticmethod
    def _entry_scope(entry: dict[str, Any]) -> tuple[list[str] | None, list[str] | None]:
        harvest_ids = entry.get("覆盖采收批次") or []
        plot_ids = entry.get("覆盖地块") or []
        return (harvest_ids or None), (plot_ids or None)

    def _publish(self, entry: dict[str, Any]) -> tuple[dict[str, Any], str]:
        """固化发布快照：总产可先行发布，待认领项随快照留痕，合作社可逐地核回。"""
        year = entry["统计年度"]
        annual_no = entry["登记编号"]
        harvest_ids, plot_ids = self._entry_scope(entry)
        summary = self.summarize(year, annual_no, harvest_ids, plot_ids)
        entry.update({field: summary[field] for field in (
            "总产量公斤", "平均亩产", "已核亩产", "待认领重量公斤", "主要品种")})
        entry["亩产口径明细"] = summary["亩产口径明细"]
        entry["发布版本"] = f"V{len(entry.get('补刊记录', [])) + 1}.0"
        entry["发布时间"] = date.today().isoformat()
        entry["发布快照"] = {
            "发布版本": entry["发布版本"],
            "发布时间": entry["发布时间"],
            "总产量公斤": entry["总产量公斤"],
            "平均亩产": entry["平均亩产"],
            "已核亩产": entry["已核亩产"],
            "待认领重量公斤": entry["待认领重量公斤"],
            "亩产口径明细": summary["亩产口径明细"],
        }
        entry["status"] = "已发布"
        entry["pending"] = False
        pending_count = sum(
            1 for item in summary["亩产口径明细"] if item["亩产状态"] == YIELD_PENDING)
        message = (
            f"年报 {annual_no} 已发布（{entry['发布版本']}）：总产量 {entry['总产量公斤']}kg 口径已核；"
            + (f"另有 {pending_count} 项待认领亩产共 {entry['待认领重量公斤']}kg，"
               "可在凭据中查看受理方与回执期限"
               if pending_count else "全部地块亩产均已核清")
        )
        return entry, message

    def _supplement(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        """地块回传审核结果后进入原申请的补刊：只认领原凭据，不新增、不重复总产。"""
        year = entry["统计年度"]
        annual_no = entry["登记编号"]
        harvest_ids, plot_ids = self._entry_scope(entry)
        old_breakdown = entry.get("亩产口径明细", [])
        pending_items = [item for item in old_breakdown if item["亩产状态"] == YIELD_PENDING]
        if not pending_items:
            return None, "没有待认领亩产项，无需补刊"

        claimed: list[dict[str, Any]] = []
        still_pending: list[dict[str, Any]] = []
        for item in pending_items:
            voucher = store.find_by_field(
                "yield_voucher", "凭据编号", item.get("凭据编号", ""))
            if voucher is None or voucher.get("status") != "已认领":
                still_pending.append(item)
                continue
            plot = store.find_by_field("plot", "登记编号", item["地块编号"])
            area = self._to_float(plot.get("面积亩数")) if plot else None
            weight = float(item["采收重量公斤"])
            avg = weight / area if area else 0.0
            claimed.append({
                **item,
                "面积亩数": area,
                "亩产状态": YIELD_COMPUTABLE,
                "平均亩产": f"{avg:.1f}kg/亩",
                "说明": (f"凭据 {voucher.get('凭据编号')} 已从原采收 {item['采收批次']} 认领，"
                         f"认领批次 {voucher.get('认领批次') or '未记录'}；只计算一次，未重复计入总产量"),
            })

        if not claimed:
            handlers = "；".join(
                f"{item['地块编号']}({item.get('凭据编号', '')})" for item in still_pending)
            return None, (
                "待认领项均未收到面积审批回执，暂不能补刊：" + handlers
                + "。可在待认领亩产凭据中查看受理方与回执期限"
            )

        new_breakdown = [
            item for item in old_breakdown if item["亩产状态"] != YIELD_PENDING
        ] + claimed + still_pending
        entry["亩产口径明细"] = new_breakdown
        summary = self.summarize(year, annual_no, harvest_ids, plot_ids)
        # 总产量必须保持不变：补刊只改亩产口径
        if summary["总产量公斤"] != entry.get("总产量公斤"):
            return None, (
                f"补刊校验失败：当前汇总总产量 {summary['总产量公斤']}kg "
                f"与发布口径 {entry.get('总产量公斤')}kg 不一致，已中止"
            )
        entry["平均亩产"] = summary["平均亩产"]
        entry["已核亩产"] = summary["已核亩产"]
        entry["待认领重量公斤"] = summary["待认领重量公斤"]
        supplement_no = len(entry.get("补刊记录", [])) + 1
        entry.setdefault("补刊记录", []).append({
            "补刊版本": f"V1.{supplement_no}",
            "补刊时间": date.today().isoformat(),
            "认领项": [
                {"地块编号": item["地块编号"], "凭据编号": item.get("凭据编号", ""),
                 "采收批次": item["采收批次"], "面积亩数": item["面积亩数"],
                 "平均亩产": item["平均亩产"]}
                for item in claimed
            ],
            "仍待认领": [item["地块编号"] for item in still_pending],
            "总产量公斤": entry["总产量公斤"],
        })
        return entry, (
            f"年报 {annual_no} 已补刊 {len(claimed)} 项亩产（V1.{supplement_no}），"
            f"总产量维持 {entry['总产量公斤']}kg 不变"
            + (f"；仍有 {len(still_pending)} 项待认领" if still_pending else "；全量亩产已核清")
        )

    # ------------------------------------------------------------------ 回查
    def plot_trace(self, entry_id: int) -> dict[str, Any]:
        """已发布轮次逐地核回：返回发布快照与当前口径的对照。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"error": f"年报 {entry_id} 不存在或已归档"}
        snapshot = entry.get("发布快照")
        if not snapshot:
            return {"error": f"年报 {entry.get('登记编号')} 尚未发布，无发布快照可回查"}
        harvest_ids, plot_ids = self._entry_scope(entry)
        current = self.summarize(
            entry["统计年度"], entry["登记编号"], harvest_ids, plot_ids)
        return {
            "年报编号": entry.get("登记编号"),
            "发布版本": snapshot.get("发布版本"),
            "发布时间": snapshot.get("发布时间"),
            "发布快照": snapshot,
            "当前口径明细": current["亩产口径明细"],
            "补刊记录": entry.get("补刊记录", []),
        }
