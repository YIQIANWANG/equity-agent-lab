# 渲染器 fork 基线（2026-10-17）

- 来源：早前的快卡线 `combo_card.py`（该技能已于 2026-10-17 整体退役，源文件不再存在于技能目录）
- 来源 sha256（退役前记录）：`d54dee613bb8e7f91a7e6eaf58678a6d4f3cf6408e7564fd30f35c4d0aa32d9c`
- fork 落点：`investing-valuation/scripts/combo_card.py`
- 校验（fork 当时）：逐位一致（diff 空）；fork 自带渲染测试 **21/21** 通过（`tests/test_combo_card.py`）
- 当前渲染器独立维护。`test_bundled_renderer_preserves_sections_in_isolation` 在临时工作目录中验证本地渲染器可独立加载并保留未核验字段。
- 渲染器现状：
  - `scripts/deep_card.py` —— 三引擎完整卡（v0.21 五段布局）
  - `scripts/quick_card.py` —— 穿透速览卡（单①层降级出口）
  - `scripts/combo_card.py` —— fork 保留版，作为 sections 契约的历史基线
- 深度卡渲染器 `scripts/deep_card.py` 当前 sha256：`ecc7f25ea2e17b737eec1524597a5785b7e06732122bd749c5f991ebc6c38bcd`（2026-10-17 加轴标签近邻避让后；每卡归档的 `engine-hashes.json` 以实际值为准）。
