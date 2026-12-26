"""Build an opt-in Desktop bundle, without touching the user's Desktop profile."""
import json
from pathlib import Path

from .agents import catalog

ROOT = Path(__file__).resolve().parents[2]
TARGET = ROOT / "integrations/dsh/equity-presets"


def declarations():
    rows = []
    for agent in catalog().values():
        key = "eal-" + agent["id"]
        # Expose research methods only. No host-wide MCP or permission overrides.
        prefix = (agent["prompt"] + "\n当前是桌面独立任务。仅按已加载的项目 Skill 解读材料。"
                  "工作台查询和归档请在工作台执行，工具未提供时明确说明，禁止编造结果。")
        rows.append({
            "id": "preset-" + key, "name": "@deepseek-ai/dsh-agent-preset",
            "config": {"id": key, "order": 300 + len(rows), "plugins": [
                {"id": "persona", "name": "@deepseek-ai/dsh-persona",
                 "config": {"prefix": agent["label"] + "\n" + prefix}},
                {"id": "skill-filesystem", "name": "@deepseek-ai/dsh-skill-filesystem",
                 "config": {"watch": False}},
                {"id": "tool-skill", "name": "@deepseek-ai/dsh-tool-skill"},
            ]}})
    return [{"insert": rows}]


def render():
    return json.dumps(declarations(), ensure_ascii=False, indent=2) + "\n"


if __name__ == "__main__":
    (TARGET / "cordis.patch.yml").write_text(render(), encoding="utf-8")
