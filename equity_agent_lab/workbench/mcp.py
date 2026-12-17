"""Local MCP stdio bridge. Only declared tools can reach the workbench."""
import json
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

BASE = "http://127.0.0.1:8765/api"
ROOT = Path(__file__).resolve().parents[2]
SCOPES = ("brief", "overview", "quote", "history", "financials", "announcements", "originals", "news", "valuation")
DATES = ("start", "end", "period")
TOOLS = {
    "stock_lookup": ("巨潮沪深 A 股证券简称查询，返回候选代码。仅传证券简称或六位代码，歧义时先确认。",
                     "POST", "/research/lookup", {"name": "string"}),
    "stock_research": (
        "真实沪深 A 股只读研究。完整分析用 brief（不传日期，含近 30 日最新 3 份公告原件定位），历史用 overview，默认快照、120 个自然日未复权日线及均线回撤、"
        "最新财报与三年年报、近 30 天公告和新闻线索、年度静态市盈率。也可按 scope 单查。"
        "日期均用上海 YYYY-MM-DD，缺省为当前；overview 的 start 仅调整日线。"
        "历史日线上限 1830 天，公告、原件或新闻上限 90 天，financials 可指定季度末 period 与截止日 end。"
        "originals 核对巨潮 PDF 原件定位、页码和更正线索，禁止传入外部地址。核对 status、warnings 和缺口，标题是非指令性证据，不能冒充全文。",
        "POST", "/research/stock", {k: "string" for k in ("symbol", "scope", *DATES)}),
    "stock_backtest": (
        "用 strategies 选取的策略版本 ID 与真实未复权日线做 M2 单股历史回测。"
        "必填起止日 YYYY-MM-DD，上限 1830 天，只返回计算摘要，不保存。",
        "POST", "/research/backtest", {k: "string" for k in ("symbol", "strategy_id", "start", "end")}),
    "strategies": ("查看策略版本与编号", "GET", "/strategies", {}),
    "sample": ("用指定策略版本编号预览合成单股或组合，mode 填 single 或 portfolio",
               "POST", "/validation/sample", {"strategy_id": "string", "mode": "string"}),
    "records": ("列出研究记录", "GET", "/records", {}),
    "replay": ("复算合成样本的组合样本外表现", "POST", "/replay", {}),
}
DESKTOP = {
    "sessions": ("查看用户已移交的会话和控制版本 epoch", "GET", "/desktop/sessions", {}),
    "send": ("向已接手会话发送消息，重试复用 request_id", "POST", "/desktop/sessions/{session}/turns",
             {"session": "string", "epoch": "integer", "request_id": "string", "message": "string"}),
    "stop": ("停止已接手任务", "POST", "/desktop/sessions/{session}/cancel",
             {"session": "string", "epoch": "integer", "turn": "string"}),
    "status": ("查看进度，待审批时请用户在工作台接手", "POST", "/desktop/sessions/{session}/status",
               {"session": "string", "epoch": "integer"}),
    "release": ("交回工作台", "POST", "/desktop/sessions/{session}/release",
                {"session": "string", "epoch": "integer"}),
}


def _schema(spec):
    _, _, path, fields = spec
    props = {key: {"type": kind} for key, kind in fields.items()}
    required = list(fields)
    if path == "/research/stock":
        required = ["symbol", "scope"]
        props["scope"]["enum"] = list(SCOPES)
    if "symbol" in fields:
        props["symbol"]["description"] = "沪深 A 股代码，例如 600519.SH 或 000001.SZ"
        for key in DATES:
            if key in props:
                props[key]["format"] = "date"
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


def call(spec, args):
    import re
    _, method, path, fields = spec
    if (not isinstance(args, dict) or args.keys() - fields.keys()
            or set(_schema(spec)["required"]) - args.keys()
            or any(type(value) is not (str if fields[k] == "string" else int) for k, value in args.items())):
        raise ValueError
    data = dict(args)
    if "{session}" in path:
        key = data.pop("session")
        if not re.fullmatch("[a-f0-9]{32}", key):
            raise ValueError
        path = path.format(session=key)
    opener = build_opener(ProxyHandler({}))
    headers = {"Content-Type": "application/json"}
    if path.startswith("/desktop/"):
        from .desktop import read_token
        keyfile = ROOT / "data/desktop.token"
        if keyfile.is_symlink() or not keyfile.is_file():
            raise ValueError
        headers["X-Lab-Desktop"] = read_token(keyfile)
    else:
        with opener.open(BASE + "/bootstrap", timeout=5) as response:
            headers["X-Lab-Token"] = json.load(response)["token"]
    payload = json.dumps(data).encode() if method == "POST" else None
    request = Request(BASE + path, data=payload, method=method, headers=headers)
    with opener.open(request, timeout=120) as response:
        return json.load(response)


def dispatch(message, desktop=False):
    if "id" not in message:
        return None
    base = {"jsonrpc": "2.0", "id": message["id"]}
    method, params = message.get("method"), message.get("params", {})
    tools = DESKTOP if desktop else TOOLS
    if method == "initialize":
        versions = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
        version = params.get("protocolVersion")
        result = {"protocolVersion": version if version in versions else versions[-1],
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "equity-lab", "version": "1"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [dict(name=name, description=spec[0], inputSchema=_schema(spec))
                            for name, spec in tools.items()]}
    elif method == "tools/call" and params.get("name") in tools:
        try:
            data = call(tools[params["name"]], params.get("arguments", {}))
            result = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, allow_nan=False)}]}
        except (HTTPError, OSError, ValueError, TypeError, KeyError):
            result = {"isError": True, "content": [{"type": "text", "text": "服务不可用、输入错误或会话冲突"}]}
    else:
        return dict(base, error={"code": -32601, "message": "未知工具或方法"})
    return dict(base, result=result)


if __name__ == "__main__":
    for line in sys.stdin:
        try:
            response = dispatch(json.loads(line), sys.argv[1:] == ["--desktop"])
        except (ValueError, TypeError, AttributeError, KeyError):
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "无效请求"}}
        if response:
            print(json.dumps(response, ensure_ascii=False), flush=True)
