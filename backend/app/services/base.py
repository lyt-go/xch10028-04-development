"""模块服务基类：共享查询、登记、动作和统计骨架，并支持跨模块数据链路查询。"""
from __future__ import annotations

from typing import Any

from app.store import store


class BaseModuleService:
    MODULE = ""
    ENTITY = ""
    LIST_FIELDS: list[str] = []
    REQUIRED_FIELDS: list[str] = []
    STATUS_ORDER: list[str] = []
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []
    ACTION_HOLD = None
    LINK_FIELD: str = ""
    LINK_TARGET: str = ""
    LINK_TARGET_FIELD: str = ""
    CROSS_CHECK: list[dict[str, Any]] = []

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        rows = list(store.rows(self.MODULE))
        for field, expected in (filters or {}).items():
            if field in self.LIST_FIELDS:
                rows = [
                    row for row in rows
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
        if keyword and self.LIST_FIELDS:
            field = self.LIST_FIELDS[0]
            rows = [row for row in rows if keyword.casefold() in str(row.get(field, "")).casefold()]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        return store.find(self.MODULE, entry_id)

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit(self.MODULE):
            return self._create_entry(values)

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    def run_action(
        self,
        entry_id: int,
        action: str,
        remark: str | None = None,
        operator: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        with store.edit(self.MODULE):
            return self._run_action(entry_id, action, remark=remark, operator=operator)

    def _run_action(
        self,
        entry_id: int,
        action: str,
        remark: str | None = None,
        operator: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        hold = self.ACTION_HOLD
        if hold and action == hold['action']:
            field = hold['match_field']
            if not entry.get(field):
                return None, f"缺少{field}，无法核验"
            if any(row.get(field) == entry[field] and row['status'] == hold['source_status']
                   for row in store.rows(hold['source'])):
                return None, hold['message']
        # 跨模块校验：按 CROSS_CHECK 规则在动作前检查上下游模块
        for check in self.CROSS_CHECK:
            if action not in check.get("actions", [action]):
                continue
            target_module = check["module"]
            target_field = check.get("target_field", self.LINK_FIELD)
            cross_rows = store.rows(target_module)
            link_val = entry.get(check.get("link_field", self.LINK_FIELD), "")
            if not link_val:
                return None, f"缺少关联字段{check.get('link_field', self.LINK_FIELD)}，无法执行{action}"
            matched = [r for r in cross_rows
                       if str(r.get(target_field, "")) == str(link_val)
                       and r.get("status") in check.get("require_statuses", [])]
            if check.get("require_exists") and not matched:
                return None, f"上游{target_module}中不存在关联记录，无法执行{action}"
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    def domain_snapshot(self) -> dict[str, Any]:
        """返回本模块的状态统计与业务对象，供其他模块读取。"""
        rows = store.rows(self.MODULE)
        by_status = {
            status: sum(1 for row in rows if row.get("status") == status)
            for status in self.STATUS_ORDER
        }
        return {
            "module": self.MODULE,
            "entity": self.ENTITY,
            "artifact": f"{self.ENTITY}状态记录",
            "count": len(rows),
            "by_status": by_status,
            "abnormal": sum(1 for row in rows if row.get("abnormal")),
        }

    def cross_ref(self, entry_id: int, direction: str = "downstream") -> dict[str, Any]:
        """查询当前记录的上游或下游关联记录。返回链路结构。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": f"{self.ENTITY} {entry_id} 不存在"}
        result = {"ok": True, "entry": entry, "links": []}
        link_field = self.LINK_FIELD
        if not link_field:
            return {"ok": True, "entry": entry, "links": [], "message": "该模块无链路配置"}
        link_val = entry.get(link_field, "")
        if not link_val:
            return {"ok": True, "entry": entry, "links": [], "message": "未填写关联字段"}
        if direction == "upstream" and self.LINK_TARGET:
            ref_rows = [r for r in store.rows(self.LINK_TARGET)
                        if str(r.get(self.LINK_TARGET_FIELD, "")) == str(link_val)]
            for r in ref_rows:
                result["links"].append({
                    "module": self.LINK_TARGET,
                    "id": r["id"],
                    "field": self.LINK_TARGET_FIELD,
                    "value": r.get(self.LINK_TARGET_FIELD),
                    "status": r.get("status"),
                })
        elif direction == "downstream":
            for module_name in store.module_names():
                if module_name == self.MODULE:
                    continue
                svc = _get_service(module_name)
                if svc and svc.LINK_TARGET == self.MODULE:
                    for r in store.rows(module_name):
                        if str(r.get(svc.LINK_FIELD, "")) == str(link_val):
                            result["links"].append({
                                "module": module_name,
                                "id": r["id"],
                                "field": svc.LINK_FIELD,
                                "value": r.get(svc.LINK_FIELD),
                                "status": r.get("status"),
                            })
        return result

    def link_chain(self, entry_id: int) -> dict[str, Any]:
        """构建从当前记录出发的完整数据链路。"""
        chain = []
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return {"ok": False, "message": f"{self.ENTITY} {entry_id} 不存在"}
        chain.append({
            "module": self.MODULE, "id": entry["id"],
            "entity": self.ENTITY, "name": entry.get(self.LIST_FIELDS[0] if self.LIST_FIELDS else "id", ""),
            "status": entry.get("status"),
        })
        current_module = self.MODULE
        current_id = entry_id
        visited = {self.MODULE}
        while True:
            svc = _get_service(current_module)
            if svc is None or not svc.LINK_TARGET:
                break
            cur_entry = store.find(current_module, current_id)
            if cur_entry is None:
                break
            link_val = cur_entry.get(svc.LINK_FIELD, "")
            if not link_val:
                break
            parent = None
            for r in store.rows(svc.LINK_TARGET):
                field = svc.LINK_TARGET_FIELD or svc.LINK_FIELD
                if str(r.get(field, "")) == str(link_val):
                    parent = r
                    break
            if parent and svc.LINK_TARGET not in visited:
                visited.add(svc.LINK_TARGET)
                ps = _get_service(svc.LINK_TARGET)
                chain.insert(0, {
                    "module": svc.LINK_TARGET,
                    "id": parent["id"],
                    "entity": ps.ENTITY if ps else "",
                    "name": parent.get(ps.LIST_FIELDS[0] if ps and ps.LIST_FIELDS else "id", ""),
                    "status": parent.get("status"),
                })
                current_module = svc.LINK_TARGET
                current_id = parent["id"]
            else:
                break
        next_mod = current_module
        next_id = current_id
        while True:
            found_children = []
            for mn in store.module_names():
                if mn in visited:
                    continue
                cs = _get_service(mn)
                if cs and cs.LINK_TARGET == next_mod:
                    for r in store.rows(mn):
                        if str(r.get(cs.LINK_FIELD, "")) == str(
                            store.find(next_mod, next_id).get(
                                cs.LINK_TARGET_FIELD or cs.LINK_FIELD, ""
                            )
                        ):
                            found_children.append(r)
            if found_children:
                for child in found_children[:3]:
                    cs = _get_service(child.get("_module", next_mod))
                    visited.add(next_mod)
                    chain.append({
                        "module": child.get("_module", ""), "id": child["id"],
                        "entity": "", "name": "",
                        "status": child.get("status"),
                    })
            break
        return {"ok": True, "chain": chain}

    def module_stats(self) -> dict[str, Any]:
        """返回模块统计摘要（含跨模块引用计数）。"""
        rows = store.rows(self.MODULE)
        refs = {}
        if self.LINK_FIELD:
            for mn in store.module_names():
                if mn == self.MODULE:
                    continue
                svc = _get_service(mn)
                if svc and svc.LINK_TARGET == self.MODULE:
                    count = sum(1 for r in store.rows(mn)
                                if any(er.get(self.LINK_TARGET_FIELD or self.LINK_FIELD, "") == r.get(svc.LINK_FIELD, "")
                                       for er in rows))
                    refs[mn] = count
        return {
            "module": self.MODULE, "entity": self.ENTITY,
            "total": len(rows),
            "by_status": {s: sum(1 for r in rows if r.get("status") == s) for s in self.STATUS_ORDER},
            "pending": sum(1 for r in rows if r.get("pending")),
            "abnormal": sum(1 for r in rows if r.get("abnormal")),
            "cross_refs": refs,
        }


# 导入延迟到函数内，避免循环依赖
_SERVICE_CACHE: dict[str, BaseModuleService] = {}


def _get_service(module_name: str) -> BaseModuleService | None:
    if module_name not in _SERVICE_CACHE:
        from app.services import service_for
        _SERVICE_CACHE[module_name] = service_for(module_name)
    return _SERVICE_CACHE.get(module_name)