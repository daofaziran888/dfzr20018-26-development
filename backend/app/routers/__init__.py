"""业务路由汇总：固定路径路由优先注册，再注册模块动态资源路由。"""
from __future__ import annotations

from app.routers import fixed, resource

ROUTERS = [fixed, resource]
