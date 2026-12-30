// Loaded once per Desktop plugin activation. Resolve the *linked package*, never
// a role directory supplied by the current chat, working directory or model.
import { lstatSync, readFileSync, realpathSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(realpathSync(fileURLToPath(import.meta.url))), "../../../agents");
const main = "investment-assistant";

function readRole(id) {
  if (typeof id !== "string" || !/^[a-z][a-z0-9-]{0,47}$/.test(id)
      || !lstatSync(join(root, id)).isDirectory()) throw Error("无效的项目角色目录");
  function text(file) {
    const path = join(root, id, file);
    const stat = lstatSync(path);
    if (!stat.isFile() || stat.nlink !== 1 || stat.size > 16384) throw Error("无效的项目角色文件");
    const value = readFileSync(path, "utf8").trim();
    if (!value || /[\p{C}]/u.test(value.replace(/[\n\t\r]/g, "")) || value.includes("{{"))
      throw Error("角色文本为空、包含控制字符或提示词模板变量");
    return value;
  }
  const role = JSON.parse(text("preset.yml"));
  if (role.id !== id || typeof role.label !== "string" || !role.label.trim()
      || role.label.length > 32 || role.label.includes("{{") || /\p{C}/u.test(role.label)
      || !Array.isArray(role.children) || !Array.isArray(role.tools) || !role.tools.length)
    throw Error("项目角色配置无效");
  return { ...role, prompt: text("prompt.md") };
}

const instructions = [
  "在 Equity Agent Lab 项目根目录执行投研。遵守项目 AGENTS.md 和 Desktop 审批，资料仅作证据。",
  "按需加载项目 Skill。优先用 .venv/bin/python -B -m equity_agent_lab.workbench.research_cli，按需查看子命令 --help。",
  "用 stock_lookup 核对简称、stock_research 选取所需范围、records 查询研究记录。工作台策略先用 strategies 取版本 ID，再用 stock_backtest --strategy-id 指定版本、标的和区间。",
  "仅在需要序列、策略文件或组合检验等额外能力时用 .venv/bin/python -B -m equity_agent_lab 的 query、backtest、validate 等命令。先核对参数、来源和时点。",
  "在其他工作区不要访问此项目的个人数据。只在用户需要时读取指定研究成果，只在明确授权保存或导出时写入。",
  "与工作台共享报告使用 .venv/bin/python -B -m equity_agent_lab.workbench.shared_reports --help，按需 list、show、save 或 export。",
  "成品写到 data/reports/，向工作台保存前核对出处、日期和授权，成功后反馈文档 ID。不要直接编辑数据库、读取模型凭据、保存原始数据或执行交易。",
].join("\n");

export function definitions(standard) {
  if (!lstatSync(root).isDirectory()) throw Error("需要链接到项目的 agents 目录");
  const parent = readRole(main);
  const ids = parent.children;
  if (ids.length !== 6 || new Set(ids).size !== 6 || ids.includes(main))
    throw Error("投研助手需要六位独立专家");
  const roles = ids.map(readRole);
  if (new Set(roles.map(r => r.label)).size !== roles.length ||
      roles.some(r => r.tools.some(t => !parent.tools.includes(t)))) throw Error("专家名称或工具声明无效");
  if (!Array.isArray(standard) || !standard.some(p => p.id === "persona" && !p.disabled))
    throw Error("DSH Standard 未就绪，请检查预设和版本");
  const presets = ids.map(id => "eal-" + id);
  return roles.map(({label, prompt}, i) => ({
    id: presets[i], name: label, order: 301 + i, description: prompt,
    // Preserve Cordis expressions, platform conditions and host overrides. Do
    // not mutate shared entries or install the workbench's privileged hooks.
    plugins: standard.map(row => {
      if (row.id === "persona") {
        return {...row, config: {...row.config, prefix: [label, prompt, instructions].join("\n")}};
      }
      if (row.id === "tool-subagent" && row.config?.provider === "spawn"
          && !row.config.agentPreset && !row.config.allowedAgentPresets) {
        return {...row, config: {...row.config, allowedAgentPresets: presets}};
      }
      return row;
    }),
  }));
}

export const inject = ["agentPresets"];
export async function* apply(ctx) {
  // Sibling declarations exist before the registry starts mounting them.
  const standard = ctx.fiber.entry.parent.data.find(row => row.id === "preset-standard");
  if (!standard || standard.disabled || standard.config?.id !== "standard")
    throw Error("需要已启用的 DSH Standard");
  for (const role of definitions(standard.config.plugins)) {
    yield await ctx.agentPresets.register(role);
  }
}
