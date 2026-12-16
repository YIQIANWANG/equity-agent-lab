// DSH 0.3.0-rc.2 ToolRuntime hook. Admit only read-only operations with known arguments.
import { createHash } from "node:crypto";

export const name = "equity-research-policy";
export const inject = ["tools", "skills"];

const optionalSkills = new Set([
  "investing-market-data", "investing-company-research", "investing-industry-research",
  "investing-valuation", "investing-options", "investing-commodity-futures",
]);
const queries = new Set([
  "mcp__equity-lab__records",
  "mcp__equity-lab__strategies",
  "mcp__equity-lab__replay",
]);
const denied = { kind: "deny", reason: "该操作不在工作台研究权限内。" };
const inventory = new Set([...queries, "mcp__equity-lab__sample", "skill",
  "mcp__equity-lab__stock_lookup", "mcp__equity-lab__stock_research", "mcp__equity-lab__stock_backtest"]);
const scopes = new Set(["overview", "quote", "history", "financials", "announcements", "news", "valuation"]);

function exact(items, allowed) {
  const names = new Set(items.map(item => item.name));
  return items.length === allowed.size && [...allowed].every(name => names.has(name));
}

function date(value) {
  return typeof value === "string" && /^(?!0000)\d{4}-\d{2}-\d{2}$/.test(value)
    && Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0, 10) === value;
}

function symbol(value) {
  return typeof value === "string" && (
    /^(?:600|601|603|605|688)\d{3}(?:\.SH)?$/.test(value)
    || /^(?:000|001|002|003|300|301)\d{3}(?:\.SZ)?$/.test(value));
}

function readOnly(name, args, skills) {
  if (!args || typeof args !== "object" || Array.isArray(args)) return false;
  const keys = Object.keys(args);
  if (queries.has(name)) return keys.length === 0;
  if (name === "skill") return keys.length === 1 && skills.has(args.name);
  if (name === "mcp__equity-lab__stock_lookup") {
    return keys.length === 1 && typeof args.name === "string" && (symbol(args.name)
      || /^(?=.*[\u4e00-\u9fff])[\u4e00-\u9fffA-Za-z0-9*ＡＢ－-]{2,16}$/.test(args.name));
  }
  const strategy = typeof args.strategy_id === "string" && /^[a-f0-9]{64}$/.test(args.strategy_id);
  if (name === "mcp__equity-lab__sample") {
    return keys.length === 2 && strategy && (args.mode === "single" || args.mode === "portfolio");
  }
  if (!symbol(args.symbol)) return false;
  if (name === "mcp__equity-lab__stock_research") {
    return scopes.has(args.scope) && keys.every(k => k === "scope" || k === "symbol"
      || (["start", "end", "period"].includes(k) && date(args[k])))
      && (!args.start || !args.end || args.start <= args.end);
  }
  return name === "mcp__equity-lab__stock_backtest" && keys.length === 4
    && strategy && date(args.start) && date(args.end) && args.start < args.end;
}

function isolatedTurn(ctx, reviewSha256) {
  const matches = reviewSha256
    ? text => text.startsWith("投研评审：") && createHash("sha256").update(text).digest("hex") === reviewSha256
    : text => /^不要调用工具。请仅回复 EAL_[0-9a-f]{8}$/.test(text);
  ctx.on("agent/created", async ({ agent }) => {
    const skills = await ctx.skills.list({scope: agent, cwd: process.cwd()});
    if (ctx.tools.getAll(agent).length || skills.length) throw new Error("隔离会话不允许工具或 Skill。");
  });
  ctx.on("tools/pre-execute", async () => denied, true);
  // Check the final envelope before the provider adapter sees it. Even a new
  // SDK prompt plugin must not silently attach a system message or tools.
  let sent = false;
  ctx.on("llm/stream", (request, next) => {
    const user = request.messages?.[0], block = user?.content?.[0];
    if (sent || request.system || request.purpose || request.tools?.length
        || request.toolHistory?.tools?.length || request.toolHistory?.updates?.length
        || request.messages?.length !== 1 || user?.role !== "user" || user.source?.kind !== "user"
        || user.content?.length !== 1 || block?.type !== "text" || typeof block.text !== "string"
        || Object.keys(block).length !== 2 || !matches(block.text)) {
      throw new Error("隔离请求与已核对的内容不符。");
    }
    sent = true;
    return next();
  }, true);
  process.stderr.write(reviewSha256 ? "EAL_REVIEW_READY_V1\n" : "EAL_PROBE_READY_V1\n");
}

export function apply(ctx, {investing = [], probe = false, reviewSha256} = {}) {
  if (reviewSha256 !== undefined
      && (probe || typeof reviewSha256 !== "string" || !/^[0-9a-f]{64}$/.test(reviewSha256))) {
    throw new Error("投研评审模式或请求指纹无效。");
  }
  if (probe || reviewSha256) return isolatedTurn(ctx, reviewSha256);
  if (!Array.isArray(investing) || !investing.every(name => optionalSkills.has(name))) {
    throw new Error("工作台投资 Skill 清单无效。");
  }
  const skills = new Set(["strategy-research", "stock-analysis", ...investing]);
  // Session restoration uses the saved preset. Check what the agent actually
  // sees, not only what this launch requested, before a turn can start.
  ctx.on("agent/created", async ({ agent }) => {
    const catalog = await ctx.skills.list({ scope: agent, cwd: process.cwd() });
    if (!exact(ctx.tools.getAll(agent), inventory) || !exact(catalog, skills)) {
      throw new Error("工作台研究工具或项目 Skill 清单不匹配。");
    }
  });
  ctx.on("tools/pre-execute", async ({ name, arguments: args }, next) =>
    readOnly(name, args, skills) ? next() : denied, true);
  process.stderr.write("EAL_POLICY_READY_V1\n");
}
