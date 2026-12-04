"""产量年报 / 待认领亩产凭据 / 地块核定 端到端场景测试。

直接运行：.venv/bin/python tests/scenario_test.py（使用独立临时库，不影响默认数据）。
"""
from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# 必须在导入 app 前指定独立数据库
_tmp = tempfile.mkdtemp(prefix="workbench-test-")
os.environ["WORKBENCH_DB"] = os.path.join(_tmp, "test.sqlite3")

from app.services import service_for  # noqa: E402
from app.store import store  # noqa: E402

annual = service_for("annual_output")
vouchers = service_for("yield_voucher")
plots = service_for("plot")
harvests = service_for("harvest")

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {name}" + (f" -> {detail}" if detail and not condition else ""))
    if not condition:
        failures.append(name)


# 1. 种子场景：同轮年报两个地块共 50kg，15kg 待认领
entry4 = store.find_by_field("annual_output", "登记编号", "ANNU-004")
check("年报轮次总产为50kg", entry4["总产量公斤"] == "50")
check("年报初始为草稿", entry4["status"] == "草稿")
breakdown = entry4["亩产口径明细"]
p4 = next(i for i in breakdown if i["地块编号"] == "PLOT-004")
p5 = next(i for i in breakdown if i["地块编号"] == "PLOT-005")
check("35kg地块亩产可计算", p4["亩产状态"] == "可计算" and p4["平均亩产"] == "5.0kg/亩")
check("15kg地块为待认领空态", p5["亩产状态"] == "待认领" and p5["平均亩产"] is None)
check("待认领项给出原因且关联凭据", "面积" in p5["说明"] and p5["凭据编号"] == "YV-2026-001")
check("待认领重量15kg", entry4["待认领重量公斤"] == "15")
check("平均亩产字段不是0而是待认领说明", "0kg" not in entry4["平均亩产"] and "待认领" in entry4["平均亩产"])

voucher = store.find_by_field("yield_voucher", "凭据编号", "YV-2026-001")
check("凭据关联原采收与地块", voucher["关联采收批次"] == "HARV-005" and voucher["关联地块"] == "PLOT-005")
check("凭据记录受理方与回执期限", voucher["受理方"] == "地块方-受理窗口" and voucher["回执期限"] == "2026-12-11")

# 2. 未回执前认领必须被拒绝
_, msg = vouchers.run_action(voucher["id"], "认领亩产")
check("面积未回执不能认领", "回执" in msg or voucher["status"] == "待认领", msg)

# 3. 重复登记同一采收+地块的凭据：幂等拒绝，不会产生第二份
dup, errs = vouchers.create_entry({
    "凭据编号": "YV-DUP", "统计年度": "2026",
    "关联采收批次": "HARV-005", "关联地块": "PLOT-005", "采收重量公斤": "15",
})
check("重复凭据被幂等拒绝", dup is None and any("已存在" in e for e in errs), str(errs))
check("库里仍只有一份凭据", len(store.rows("yield_voucher")) == 1)

# 4. 合作社当天可发布已核口径（总产先行，待认领随快照留痕）
published, pub_msg = annual.run_action(entry4["id"], "发布年报")
check("年报发布成功", published is not None and published["status"] == "已发布", pub_msg)
check("发布后总产仍为50kg", published["总产量公斤"] == "50")
check("发布消息提示待认领受理信息", "待认领" in pub_msg and "15" in pub_msg, pub_msg)
check("发布快照已固化", bool(published.get("发布快照")) and published["发布快照"]["总产量公斤"] == "50")
check("重复发布被拒绝", annual.run_action(entry4["id"], "发布年报")[0] is None)

# 5. 已发布轮次逐地核回
trace = annual.plot_trace(entry4["id"])
check("逐地核回包含快照与当前口径", "发布快照" in trace and "当前口径明细" in trace)
snap_plots = {i["地块编号"]: i for i in trace["发布快照"]["亩产口径明细"]}
check("快照中可逐地核回两地块", set(snap_plots) == {"PLOT-004", "PLOT-005"})
check("快照保留待认领空态", snap_plots["PLOT-005"]["亩产状态"] == "待认领")

# 6. 地块方回传审核结果：回执回填面积
plot5 = store.find_by_field("plot", "登记编号", "PLOT-005")
_, receipt_msg = plots.run_action(plot5["id"], "回执回填", {"面积亩数": "3.0"})
plot5 = store.find_by_field("plot", "登记编号", "PLOT-005")
check("回执回填成功", plot5["status"] == "已确认" and plot5["面积亩数"] == "3", receipt_msg)
no_area, no_area_msg = plots.run_action(
    store.find_by_field("plot", "登记编号", "PLOT-004")["id"], "回执回填", {})
check("回执缺面积被拒绝", no_area is None and "面积" in no_area_msg, no_area_msg)
voucher = store.find_by_field("yield_voucher", "凭据编号", "YV-2026-001")
check("受理结果回传凭据", voucher["受理情况"] == "已回执" and voucher["面积亩数"] == "3")

# 7. 从原采收认领：只算一次
claimed, claim_msg = vouchers.run_action(voucher["id"], "认领亩产", {"认领批次": "CLAIM-001"})
voucher = store.find_by_field("yield_voucher", "凭据编号", "YV-2026-001")
check("认领成功", claimed is not None and voucher["status"] == "已认领", claim_msg)
check("认领亩产=15/3=5.0", voucher["认领平均亩产"] == "5.0kg/亩", claim_msg)
harvest_count_before = len(store.rows("harvest"))
_, second_msg = vouchers.run_action(voucher["id"], "认领亩产")
check("重复认领被拒绝、不重算两份",
      voucher["status"] == "已认领" and "不会重算" in second_msg, second_msg)
check("认领没有新增采收批次", len(store.rows("harvest")) == harvest_count_before)

# 8. 补刊进入原申请：总产量不变，亩产转为全量
supplemented, sup_msg = annual.run_action(entry4["id"], "补刊亩产")
supplemented = store.find_by_field("annual_output", "登记编号", "ANNU-004")
check("补刊成功", supplemented is not None, sup_msg)
check("补刊后总产量维持50kg", supplemented["总产量公斤"] == "50", sup_msg)
check("补刊后待认领重量清零", supplemented["待认领重量公斤"] == "0")
new_p5 = next(i for i in supplemented["亩产口径明细"] if i["地块编号"] == "PLOT-005")
check("补刊后15kg亩产可计算且不借面积", new_p5["亩产状态"] == "可计算" and new_p5["平均亩产"] == "5.0kg/亩")
check("补刊记录留痕", len(supplemented["补刊记录"]) == 1 and supplemented["补刊记录"][0]["认领项"][0]["凭据编号"] == "YV-2026-001")
check("无待认领时再次补刊被拒绝", annual.run_action(entry4["id"], "补刊亩产")[0] is None)

# 9. 无采收 vs 待认领 vs 真实零均值 三态区分
new_plot, perr = plots.create_entry({
    "地块编号": "PLOT-009", "面积亩数": "2.0", "土壤类型": "黄绵土",
    "登记编号": "PLOT-009", "负责人": "测试",
})
check("新地块登记成功", new_plot is not None, str(perr))
plots.run_action(new_plot["id"], "登记地块")
check("新地块登记动作后已确认", store.find("plot", new_plot["id"])["status"] == "已确认")
zero_h, herr = harvests.create_entry({
    "采收日期": "2026-12-01", "采收部位": "根部", "鲜重公斤": "0",
    "登记编号": "HARV-009", "关联地块": "PLOT-009",
})
check("零重量采收可登记", zero_h is not None and zero_h["status"] == "草稿", str(herr))
harvests.run_action(zero_h["id"], "登记采收")
summary = annual.summarize("2026", "ANNU-X")
states = {i["地块编号"]: i for i in summary["亩产口径明细"]}
check("零重量显示真实零均值而非无法计算",
      states["PLOT-009"]["亩产状态"] == "可计算" and "0.0kg/亩" in states["PLOT-009"]["平均亩产"])

# 2027 年度完全没有采收：空态必须是「无法计算」而不是 0
empty_summary = annual.summarize("2027", "ANNU-EMPTY")
check("无采收年度不显示0亩产", "无法计算" in empty_summary["平均亩产"] and "0" not in empty_summary["平均亩产"])
check("无采收地块单列无采收状态",
      all(item["亩产状态"] == "无采收" for item in empty_summary["亩产口径明细"])
      and bool(empty_summary["亩产口径明细"]))
empty_annual, _ = annual.create_entry({"统计年度": "2027"})
check("无采收年度禁止发布", annual.run_action(empty_annual["id"], "发布年报")[0] is None)

# 10. 待确认采收不能进总产量（HARV-003 300kg 被排除）
check("待确认采收不计入总产", summary["总产量公斤"] == "1350", summary["总产量公斤"])

# 11. 已确认但未归属地块的采收：进总产、亩产待认领空态、且不挂地块凭据
unowned, uerr = harvests.create_entry({
    "采收日期": "2026-11-30", "采收部位": "根部", "鲜重公斤": "7",
    "采收方法": "人工", "登记编号": "HARV-UNOWNED",
})
check("未归属采收可登记", unowned is not None, str(uerr))
harvests.run_action(unowned["id"], "登记采收")
unowned_annual, _ = annual.create_entry({
    "统计年度": "2026", "登记编号": "ANNU-UNOWNED",
    "覆盖采收批次": ["HARV-UNOWNED"],
})
u_breakdown = unowned_annual["亩产口径明细"]
u_pending = next(i for i in u_breakdown if i["采收批次"] == "HARV-UNOWNED")
check("未归属采收计入总产", unowned_annual["总产量公斤"] == "7")
check("未归属采收为待认领空态", u_pending["亩产状态"] == "待认领" and u_pending["平均亩产"] is None)
check("未归属原因说明采收未归属", "归属" in u_pending["说明"])
check("未归属采收不挂地块凭据", "凭据编号" not in u_pending)
check("未归属不产生新凭据", all(v["关联采收批次"] != "HARV-UNOWNED" for v in store.rows("yield_voucher")))
check("无采收地块与待认领分开显示",
      any(i["亩产状态"] == "无采收" for i in u_breakdown))

# 12. 外部事务中命中已存在凭据并回填关联年报：必须真正落库（跨模块事务）
with store.edit("yield_voucher"):
    target = store.find_by_field("yield_voucher", "凭据编号", "YV-2026-001")
    target["关联年报"] = ""
# 在年报事务里直接幂等取得凭据，触发已存在命中 + 关联年报回填
with store.edit("annual_output"):
    returned = vouchers.ensure_voucher(
        harvest_id="HARV-005", plot_id="PLOT-005", year="2026",
        annual_id="ANNU-NEW-REF")
check("幂等返回同一份凭据、未新建", returned["凭据编号"] == "YV-2026-001")
refreshed = store.find_by_field("yield_voucher", "凭据编号", "YV-2026-001")
check("外部事务回填凭据关联年报已落库", refreshed.get("关联年报") == "ANNU-NEW-REF",
      str(refreshed.get("关联年报")))

print()
if failures:
    print(f"{len(failures)} 项失败：{failures}")
    sys.exit(1)
print("全部场景通过")
