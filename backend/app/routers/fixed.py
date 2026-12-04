"""固定路径接口：跨模块查询、链路追踪、年报逐地核回等。

独立路由并在资源动态路由之前注册，避免 /api/{module}/{entry_id} 抢先匹配
/chains/check、/refs/{module} 这类固定路径。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.chain import check_all_chains, trace_full_chain
from app.services import service_for
from app.store import store

router = APIRouter(prefix="/api", tags=["业务资源"])


@router.get("/cross/{source_module}/{source_id}/{target_module}")
def cross_module_query(
    source_module: str,
    source_id: int,
    target_module: str,
    link_field: str = Query(default="关联地块"),
) -> dict[str, Any]:
    """跨模块关联查询：查询 target_module 中引用 source_module 中 source_id 的记录。

    例如: GET /api/cross/plot/1/harvest?link_field=关联地块
    返回地块 1 关联的所有采收记录。
    """
    target_service = service_for(target_module)
    if target_service is None:
        raise HTTPException(status_code=404, detail=f"未知目标模块：{target_module}")
    items = store.query_cross_module(source_module, source_id, target_module, link_field)
    source_entry = store.find(source_module, source_id)
    return {
        "source": {"module": source_module, "id": source_id, "entry": source_entry},
        "target_module": target_module,
        "link_field": link_field,
        "items": items,
        "count": len(items),
    }


@router.get("/refs/{module}")
def module_references(module: str) -> dict[str, Any]:
    """查看指定模块的跨模块引用关系。

    返回：该模块引用了哪些模块，以及哪些模块引用了该模块。
    """
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    refs_out = store.get_cross_ref_targets(module)
    refs_in = store.get_referencing_modules(module)
    return {
        "module": module,
        "entity": service.ENTITY,
        "references_out": {field: target for field, target in refs_out.items()},
        "referenced_by": [{"module": m, "via_field": f} for m, f in refs_in],
    }


@router.get("/trace/{module}/{entry_id}")
def trace_entry_chain(module: str, entry_id: int) -> dict[str, Any]:
    """全程链路追踪：从任意模块的记录出发，向上追溯所有上游依赖，向下查找所有下游引用。

    例如: GET /api/trace/harvest/1 可看到采收批次1的完整上下游链路。
    """
    if service_for(module) is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    result = trace_full_chain(module, entry_id)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result


@router.get("/chains/check")
def check_chains() -> dict[str, Any]:
    """全链路完整性校验：检查所有三条业务链路的跨模块引用是否都有效。

    返回每个品种的链路状态、缺失项和汇总信息。
    """
    return check_all_chains()


@router.get("/annual_output/{entry_id}/plot-trace")
def annual_plot_trace(entry_id: int) -> dict[str, Any]:
    """已发布年报轮次逐地核回：发布快照与当前口径、补刊记录对照。"""
    service = service_for("annual_output")
    result = service.plot_trace(entry_id)
    if "error" in result:
        raise HTTPException(status_code=404, detail=result["error"])
    return result
