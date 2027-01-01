"""Experimental single-room boundary. No services, injected Store.

Separate degraded status on read/write failure; a detected warning is returned
even if durability fails. Never overwrite another room or unknown schema.
"""
import asyncio
from .lab22_adapter import LabAdapter


class Session:
    def __init__(self,entry_id,cfg,store):
        self.entry_id=entry_id
        self.cfg=dict(cfg)
        self.store=store
        self.lock=asyncio.Lock()
        self.adapter=self.saved=None
        self.degraded=None

    def _storage_problem(self,result,status):
        result=dict(result,mold_storage_status=status)
        # Unknown saved history, or failed persistence of a clear, is not
        # proof of recovery. Preserve a new locally observed warning.
        if result.get("mold_status") not in ("warning","disabled"):
            result["mold_previous_warning_unresolved"]=True
            if result.get("mold_status")!="data_missing":
                result["mold_status"]="unresolved"
                result["mold_evidence_status"]="unresolved"
                result["mold_action"]="storage_unresolved"
        return result

    async def observe(self,now,states,choice):
        async with self.lock:
            if self.adapter is None:
                try:
                    saved=await self.store.async_load()
                except Exception:
                    if self.degraded is None:
                        self.degraded=LabAdapter(self.cfg)
                    result=self.degraded.observe(now,states,choice)
                    return self._storage_problem(result,"load_failed")
                if saved is not None and (not isinstance(saved,dict) or
                    saved.get('version')!=1 or saved.get('entry')!=self.entry_id or
                    not isinstance(saved.get('data'),dict)):
                    # Preserve original storage untouched and propagate explicit
                    # schema mismatch (existing API).
                    raise ValueError('Unexpected room or schema')
                data=saved and saved['data']
                if self.degraded is not None and self.degraded.export()["warning_open"]:
                    data=dict(data or {},warning_open=True)
                self.adapter=LabAdapter(self.cfg,data)
                self.saved=saved and saved['data']
                self.degraded=None
            result=self.adapter.observe(now,states,choice)
            data=self.adapter.export()
            if data!=self.saved:
                try:
                    await self.store.async_save(dict(version=1,entry=self.entry_id,data=data))
                except Exception:
                    # No silent clear, no claim of persistence, retry at next
                    # observation. A process crash before retry may lose a
                    # new warning: real Store/notification design still open.
                    return self._storage_problem(result,"save_failed")
                self.saved=data
            return dict(result,mold_storage_status="ok")
