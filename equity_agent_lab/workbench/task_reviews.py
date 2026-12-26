"""Bind consent to one archived thesis, material digest, route and web grant."""
from __future__ import annotations

from pydantic import Field, StrictBool

from ..backtest.data import fingerprint
from . import reviews
from . import store as records
from .store import Conflict
from .theses import Input, Key, require_active


class Preview(Input):
    task_id: Key
    epoch: int = Field(gt=0)
    model_id: str | None = Field(None,pattern="^[a-f0-9]{32}$")


class Launch(Preview):
    request_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,80}$")
    authorized: StrictBool
    approval: Key


def latest(store, thesis):
    if thesis:
        return next((r["id"] for r in store.all("reviews") if r.get("thesis_id")==thesis), None)


def _preview(panel, key, body, *, replay=False):
    chat = panel.chat
    chat.check(key,"web",body.epoch)
    saved = chat.store.get("archives",body.task_id)
    if saved["session_id"] != key or not saved["saved"].get("thesis"):
        raise Conflict("请从该会话已归档的论点版本发起评审")
    thesis = saved["saved"]["thesis"]
    if not replay:
        require_active(chat.store, thesis)
    route = chat.catalog.resolve(body.model_id or chat.catalog.model_for("equity-research"))
    result = {"thesis_id": thesis, "material": reviews._material(chat.store,thesis,records.now()),
              "model": {"id": route.id,"provider": route.provider,"model": route.model},
              "roles": ["多头","空头","行业","财务","风险"],"limit": 5}
    approval = fingerprint(["task-review",key,body.epoch,body.task_id,saved["approval"],result])
    return dict(result, approval=approval, existing=latest(chat.store,thesis))


def register(app,panel):
    @app.post("/api/sessions/{key}/review/preview")
    async def preview(key:str,body:Preview):
        return _preview(panel,key,body)

    @app.post("/api/sessions/{key}/review/start")
    async def launch(key:str,body:Launch):
        if not body.authorized:
            raise ValueError("请核对评审材料、模型与五次调用上限后授权")
        request = fingerprint(["review-task",key,body.task_id,body.request_id])
        prior = panel.store.find("reviews", fingerprint(["review",request]))
        plan = _preview(panel,key,body,replay=prior is not None)
        if plan["approval"] != body.approval:
            raise Conflict("材料或模型变化，请重新预览")
        if plan["existing"] and not prior:
            raise Conflict("该归档已有评审，请打开原评审。重新发起请在评审页单独授权")
        result = panel.start(reviews.Start(request_id=request,authorized=True,
                             thesis_id=plan["thesis_id"],model_id=plan["model"]["id"]))
        return {"id":result["id"]}
