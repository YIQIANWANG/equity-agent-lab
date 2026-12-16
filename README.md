# Equity Agent Lab

用 [DeepSeek Harness（DSH）](https://github.com/deepseek-ai/deepseek-harness) 研究股票和验证投资策略。Agent 负责提出假设、组织证据和解释结果，Python 负责可复算的指标与交易模拟。**公开数据按需获取，只保存策略、实验记录和最终研究成果。**

Equity Agent Lab 工作台提供内置 DSH 对话、策略管理、历史验证、[策略实验室](#策略实验室)、前向模拟、股票追踪、报告、[投资论点](#投资论点与研究记忆)、[产业链研究](#产业链研究)、[事件日历](#催化剂与事件跟踪)与定时任务。DSH Desktop 保留为可选入口，日常使用无需打开桌面端。详见[整体架构](#整体架构)和[开发计划](#开发计划)。

工作台的当前验收进度见[开发计划](#开发计划)。两个独立的 DSH 项目 Skill 共用[统一数据查询](#统一数据查询)、[单股回测](#策略定义与回测)、[组合验证](#多股票选股与样本外验证)和[联合研究](#候选股票联合研究)。[周期任务](#周期执行与历史比较)复用相同的研究引擎，调度与结果保存均需显式启用。

### 启动工作台

在 macOS 仓库根目录运行，使用 Python 3.9+、Node 22.12+ 和 npm。先构建网页，再启动同源服务。

```sh
mkdir -p tmp
export TMPDIR="$PWD/tmp"
python3 -m venv .venv
.venv/bin/python -m pip install 'pip>=23'
.venv/bin/python -m pip install -e '.[workbench,test]'
(cd frontend && npm ci && npm run build)
.venv/bin/python -B -m equity_agent_lab.workbench
```

打开 [本机工作台](http://127.0.0.1:8765)。仅在可信的单用户计算机上使用。服务只监听回环地址，拒绝跨站请求。同机进程可访问控制服务，不能将端口公开或反向代理给其他用户。服务一次启动一个进程。业务状态保存在 `data/lab.sqlite3`，已有研究文件从 `results/` 读取。两者均不提交。临时文件放在 `tmp/`，可在相关进程退出后清理。

进入[模型与服务](#模型与服务)检查本地后端、DSH 和调度器，设置各类研究的默认模型。聊天支持桌面 GPT 绑定和独立 DSH 配置。默认使用 PATH 中的 `dsh`。工作台按 SDK 的事件粒度传送文本块，非逐 token 承诺。不要发送原始行情序列、公告原文或凭据。DSH 自身维护会话记录。

DSH 会自动启动[研究用 MCP 服务](#mcp-工具如何工作)，无需另开终端。桌面端可选的 `--desktop` 入口只用于会话控制。详见[逐阶段验收](docs/acceptance.md)。

#### 让聊天自主研究股票

绑定下文的模型后，按[个人投资 Skill 接入步骤](#3-可选接入个人投资-skill)链接已有扩展。打开[工作台聊天](http://127.0.0.1:8765/#chat)，**新建会话**，点击「个股分析」或直接提问。升级或变更 Skill 后请用新会话，旧会话的预设清单可能不同。

> 分析贵州茅台，结合行情、走势、财报、公告和新闻，解释估值与主要风险。请注明来源、时点和证据缺口。

工作台按 DSH 的实际事件显示加载成功的 Skill，查询结果卡显示各项的「已取得」「需复核」或「未取得」。这些状态说明程序的取数与校验结果，不能代替原件复核。回答中的公告和新闻链接只有与本轮已返回的可信索引地址完全相符时才可点击。个人扩展按问题独立加载，完整个股分析通常使用股票分析、市场数据和公司研究，涉及估值时再用估值 Skill。执行入口是下表的 MCP 工具，个人 Skill 中的 Shell 脚本不会自动运行。

| 聊天指令示例 | 自动执行的工具 | 结果和限制 |
| --- | --- | --- |
| 查贵州茅台的代码 | `stock_lookup` | 巨潮资讯的沪深 A 股简称和代码候选。多义名称先确认 |
| 分析这家公司的近期表现 | `stock_research` 的 `overview` | 腾讯与新浪行情快照，近 120 个自然日的未复权日线指标，最新可核实财报与近三年年报，近 30 天巨潮公告、东方财富新闻线索，以及已披露年报基本 EPS 对应的静态市盈率 |
| 只看 600519.SH 近一个月的公告 | `stock_research` 单项查询 | 支持 `quote`、`history`、`financials`、`announcements`、`news` 和 `valuation`。公告与新闻各展示最多 12 条，仅含标题、时间与链接。新闻只筛选搜索首屏，可能漏报 |
| 用 three-down 第 1 版验证 600519.SH 在 2025 年的表现 | `strategies` → `stock_backtest` | 用不可变策略版本和真实未复权日线运行 M2，返回费用、收益与回撤等摘要，不保存。缺行时停止，不用合成数据补缺 |

日期以北京时间为准。公开快照可能有延迟。区分行情时间、请求完成时间和最近交易时段。`price_check` 表示双源同价、盘中异时异价或单源，不能据此推断交易所到行情源的延迟。15:30 前只计算此前已收盘的日线。价格涨跌不含再投资，不代表策略收益。日线区间最多 1830 个自然日，公告或新闻最多 90 天。历史截止日不会引入现时快照或现时估值。财报按披露日和更新日筛选，无法还原所有历史修订。`revenue` 取合并利润表的营业总收入，这一口径可能包含利息收入，不能与营业收入混用。静态市盈率使用报价和可核实的年度正 EPS，缺少输入时保留空缺。当前聊天工具不提供期权、商品期货行情或公告全文。

研究查询会把必要的证券简称、代码、期间等发送给固定公开数据源。DSH 和所选模型会处理对话、所用 Skill 的说明、工具摘要及证据定位。原生 Skill 工具也可能带上本机项目的绝对路径。DSH 按其会话机制保存上下文。工作台不缓存原始数据或自动归档回答。保存报告、创建策略版本、修改追踪与启停任务需在业务页面确认。勿把敏感信息发给模型。

#### 策略与会话

首页汇总本地研究记录。打开[策略管理](http://127.0.0.1:8765/#strategies)，选择已有策略，点击「创建新版本」或「新建策略」。在八组规则右侧选择「从版本复用」，只复制该组参数，其余草稿保持不变。可以从不同策略各取一组，再调整数值。保存后按完整定义绑定实验，来源策略后续修改不会改变当前版本。详见[策略组件化](#策略组件化)。

点击「讨论此版本」或「讨论此结果」将明确的对象编号交给助手。关联实验包含参与训练的所有候选版本。刷新后恢复同一会话，工作台进程重启后保留标题、对象引用和 DSH 续聊编号，之前的聊天正文不写入工作台数据库。

#### 历史验证

在「历史验证」选择单股或组合和策略版本。合成样本不联网。在线单股提供代码和起止日，组合还需要在选股当时可得的股票池、训练截止日、验证结束日和基准。示例名单仅供说明，不能代替真实历史成分。组合在样本外重置持仓与本金，曲线以各阶段独立起点归一，不能拼成连续账户。点选曲线或用方向键查看净值。

默认只预览。勾选「保存结果」会将 M5 格式摘要放入 `results/`，把该实验的衍生净值、基准相对值和模拟订单存入 SQLite，供成果详情重开。旧 CLI 记录没有这些附加图表。MCP 的 `sample` 工具仅预览合成数据，不保存。

#### 策略实验室

在[策略实验室](http://127.0.0.1:8765/#lab)比较不同参数的策略版本。先在「策略管理」保存候选版本，再固定测试条件。实验室复用[组合验证](#多股票选股与样本外验证)的计算引擎和训练选优规则。

1. **选好候选版本和区间**。选 1 至 12 个版本，单股初始资金、费率和原滑点须相同。合成样本使用[示例计划](examples/screen.json)和[合成行情](examples/research.json)。在线模式需要核对真实历史名单、可得日、应有数量、训练截止日、样本外结束日和基准。选股日、训练截止日、样本外结束日须是依次递增的交易日。
2. **运行预检**。系统核对交易日历、不复权日线、选股所需财报的披露和更新日期、选股日的基准收盘点位及规则冲突。此时仅使用截至选股日的价格。按当日收盘价和原成本、压力成本估算能否买入最低股数，提示资金或指标历史不足。实际订单仍按信号后的开盘价、限价和费用撮合。预检不保存实验。
3. **锁定实验**。展开候选版本和选股计划，确认后勾选「已核对实验参数与样本外区间」。锁定会重新核对选股依据、日历和基准锚点，保存完整配置和指纹。参数一旦改动就要重新预检。锁定后可从「实验记录」回来继续。若先前依据发生修订，须核对后重新锁定。
4. **运行并保存**。确认后，系统先比较训练期结果，冻结胜出版本，再读取样本外价格。按原始成本和增加滑点两种情景分别模拟同一版本。额外滑点可填 1 至 500 个基点的整数，每次买入和卖出各自增加，可能改变成交数量、拒单和后续信号。压力情景不会改变训练胜者。
5. **回看与讨论**。已完成的同一实验直接打开原结果。实验编号覆盖预检配置及依据，训练冻结指纹对应选股和训练结果，基线验证指纹可与相同输入的 `validate` 结果核对。「讨论实验」把选定实验的日期、来源、基准和结果摘要交给策略助手。原始行情、整份股票池及原始财报不会随摘要带入。改参数再看同一段行情会削弱独立性，下一轮独立检验应另留新区间。

**用合成样本复核**。保留默认的 `one-down` 和 `three-down` 第 1 版，训练截至 2025-01-17，样本外截至 2025-01-24，额外滑点填 10 bp。训练胜者为 `three-down`。样本外共 5 个交易日，模拟成交 1 笔。

| 成本情景 | 样本外收益 | 基准收益 | 超额收益（百分点） | 最大回撤 |
| --- | ---: | ---: | ---: | ---: |
| 原始成本 | 0.4548% | −1.980198% | 2.434998 | 0.0452% |
| 每边增加 10 bp | 0.4348% | −1.980198% | 2.414998 | 0.0652% |

**市场阶段**按前一交易日的基准涨跌幅分组。超过 0.5% 为上行，低于 −0.5% 为下行，其余为震荡。样本外第一天使用训练截止日已知的涨跌幅。每组单独连乘对应交易日的组合与基准收益，可能跨越不连续日期。合成示例有 2 个上行日和 3 个下行日，震荡组无样本，显示「—」。分组只用于解释原成本下的表现，未参与选股或交易。

实验锁定内容和最终摘要存放在本机 `data/lab.sqlite3`。运行期间在内存中共用日线和指数，结束后释放。实验室不会额外写入 `results/`，也不会自动调用模型或下单。

#### 前向模拟

「模拟收益」绑定证券与不可变策略版本。点击「启用模拟」后从上海当日开始，15:30 后从次日开始，休市跳过。指标窗口从启用后累计。点击「手动更新」会补齐到最近一个已完成的收盘日。启用和更新不会下单，也不会改变历史实验。

每次补跑按需重取启用以来的日线及策略要求的指数。发现已结期间的行情或指数修订、缺行、备用源缺少公司行为标识或账簿不一致时停止，先核对数据源。账户保存现金、持仓、净值、待执行信号、模拟订单和校验指纹。

#### 股票追踪

在「股票追踪」添加证券、关注理由、要看的指标和假设失效条件。行情只在点击查询时请求，分别展示数据源快照时间、应用取数时间和警告。自选记录只保存指标名称。事件适合记录自己的研究判断及来源定位，请勿粘贴整份公告或行情序列。

「讨论此股」会把当前版本的追踪资料交给会话。更新或删除后，旧会话不会自动读取重建的内容，请从最新版本重新发起讨论。删除清空追踪项并保留防止旧请求覆盖新数据的编号和版本，不会撤回既有 DSH 会话。

#### 研究报告

在已完成的回答下选择「归档回答」，保留回答最后一段中的连续结论原文，填写证据日期和来源定位，人工核对后勾选确认。普通对话和工具输出不会自动归档。自动校验只能识别部分原始资料和凭据格式，请核实摘录不含敏感信息。证据定位由归档者提供，不代表系统已经核实原件。

归档至已有报告会产生新版本。可在「研究报告」中比较版本、查看来源会话与内容指纹，或选择旧版继续讨论。工作台重启后，可以从已保存的报告发起讨论。

#### 投资论点与研究记忆

1. 在「股票追踪」或「研究报告」选定版本，点击「提炼论点」。追踪项用关注理由和失效条件预填草稿，提供已发生的事件供筛选。报告用归档摘录首句起草假设。提炼规则在本地运行，打开草稿不会保存论点或调用模型。
2. 将假设改写成能复核的判断。例如「下一期前五大客户收入占比将下降」。把每条线索列为支持或反对，核对证据简述、来源定位和**可得日**。可得日是当时能获知该信息的日期，可能晚于事件日。没有证据的一侧要写明缺口。超过长度限制的内容请自行摘要。
3. 写下能推翻假设的条件，选择今天或以后的复核日，核对后勾选确认并保存。工作台按复核日排列论点并提示到期。只有最新版可以「修订论点」，保存后产生独立新版本。原追踪被修改、删除或重建时，已确认的论点仍然保留，旧来源链接会提示版本失效。
4. 打开[投资论点](http://127.0.0.1:8765/#theses)，用「回看日期」查看上海时间当日结束前已保存的版本。选今天时截止本次查询。假设 4 月 8 日才补录一条 4 月 3 日公开的反证，回看 4 月 5 日仍只显示补录前的版本。历史模式只读，点击「回到今天」退出。若从固定版本链接进入，退出回看后会返回该链接指向的版本。
5. 在常规视图选择任一版本并点击「讨论此版本」。新会话默认用股票分析模型，发送问题时只带入选定版的论点、证据摘要和来源标识。后续修订不会改写该会话的上下文。模型还可按问题查阅当前资料，做历史核对时应以只读回看页为准。

每版独立保存在本机 `data/lab.sqlite3`，记录来源版本、服务器保存时间和内容指纹。需要人工核实证据日期、方向及原件。工作台不会自动归档聊天、复制整份追踪或为复核日期注册系统任务。

#### 产业链研究

打开[产业链研究](http://127.0.0.1:8765/#chains)，点击「新建产业链」。也可在「投资论点」选定版本后点击「新建产业链」，第一条关系会预选该版论点。先说明你研究的产品、地区、客户或场景，再按**上游 → 下游**记录关系。

以下是合成示例，演示如何区分两段传导的证据。

| 上游 → 下游 | 影响机制 | 来源与可得日 | 证据性质与不确定性 |
| --- | --- | --- | --- |
| 样本材料公司 → 精密加工 | 原料合同按季度调价，先影响采购成本 | 合成合同第 2 页，2025-01-17 | 有据可查。仍需核对采购量和合同覆盖比例 |
| 精密加工 → 样本设备公司 | 加工厂可能把成本转入设备报价 | 合成访谈第 4 页，2025-01-20 | 研究推断。客户议价权和库存可能延缓传导 |

- **核对并保存**。端点可选公司或关键环节，至少要有一家公司。每份研究可填 1 至 32 条关系。添加关系时沿用上一条下游，可改成其他节点。同一研究中，相同类型和名称代表同一对象。公司可选填沪深 A 股代码，重复使用时名称和代码要一致。每条关系都需要来源、可得日、影响机制、证据性质及不确定性，可分别关联固定版本的投资论点。
- **从公司反查**。在「股票追踪」点击「反查产业链」，或在产业链页面输入公司全名或沪深代码。代码只能匹配已填代码的公司。默认查询每份研究的最新版。点击关系中的公司可只查当前版本。结果包含直接关系和多段路径，向上查也按供货方向展示。展开路径可逐段核对依据、跳回对应论点及产业链版本。
- **理解范围**。示例中从设备公司向上查，会同时看到「精密加工 → 样本设备公司」和「样本材料公司 → 精密加工 → 样本设备公司」。不同研究不因同名节点而自动拼接。每条路径不重复经过同一节点，最多追溯 6 段，单次最多显示 100 条路径，超过时页面会提示。未收录的公司或关系无法查出。
- **修订与讨论**。用户核对后才会保存。修订最新版会产生新版本，旧版仍可查询和讨论。「讨论此版本」默认使用股票分析模型，提问时会带入所选版的范围、关系、证据和关联论点编号。其他版本和论点正文不会自动带入。安装 `investing-industry-research` 后，研究预设会引导模型使用该扩展。

「有据可查」「研究推断」「待核实」由录入者判断。反查基于本机已保存的关系，未自动爬取供应商名单或验证原件。上下游相连本身无法证明涨价会传到终端，也无法确定利润变化。

#### 催化剂与事件跟踪

在「投资论点」选定一版判断，点击「跟踪事件」。也可从[事件日历](http://127.0.0.1:8765/#events)浏览全部论点，按日期、到期事项、新增内容、支持证据或反证筛选。每条论点只有最新版的复核日会进入到期清单。修订后，旧版的计划、核对结果和简报仍留在原版。

以下用合成的客户结构研究演示一个跟踪周期。

1. 在「记录事件」选择「催化剂计划」，填写预计披露日、需要验证的指标和计划来源。例如「4 月 20 日核对前五大客户占比」。确认保存后，计划到期会在日历中提示，尚不能据此判断预期兑现。
2. 如果 4 月 18 日提前披露，点击原事项的「核对计划」，把证据可得日填为 4 月 18 日。假设原判断是收入来源将更分散，而披露显示集中度上升，可选择「反证」并填写摘要和原件页码。结果也可以是支持证据或「无方向或取消」。每项计划只能核对一次，其他独立证据可用「记录事件」追加。
3. 选定论点版本，点击「预览简报」。预览包含**该版本所有日期**尚未收录的计划和证据。核对后勾选确认，再点击「生成简报」。若本期只有反证，之前的计划会作为关联背景展示。没有新增条目、仅跨日或到期都不会新增一期。若预览期间有新条目，刷新后重新核对。
4. 过往各期可在该版日历重开。「讨论简报」新建股票分析会话，提问时带入本期条目、对应计划、原假设、失效条件和复核日。后续修订和其他期次不会自动并入。模型按问题还可能另查资料。需要严格还原当时所见，请用日历的「回看日期」，按上海时间只读查看当日结束前已保存的记录。4 月 21 日才补录的 4 月 18 日反证，在 4 月 20 日的回看中仍不可见。

**去重范围**为同一论点版本、同类材料（计划或事实）、同日、同摘要。比较前统一全半角等字符形式、合并连续空白。仅换转载来源会沿用首次记录。与原论点证据重复、方向或关联不一致时会提示核对。改写后的近义表述仍需人工辨别。

本功能只保存用户确认的简短记录与简报引用。简报由本地程序汇总，和「研究报告」的聊天摘录分开。系统不会自动抓取公告、后台调用模型或发出推送。日期、方向及来源仍需人工核对。

#### 定时任务

「定时任务」使用工作台内的单一调度器。新建时填写上海工作日执行时间（15:30 起）、回看的自然日数、选股计划和是否把筛选结果交给 DSH 做后续分析。请把模板改成自己能核实历史可得性的股票池。默认停用，可先点击「立即执行」检查最近已完成的收盘日。手动与计划执行都会保存选股摘要。开启后续分析会向所配置的模型提供候选名单及研究上下文，需自行确认模型环境与数据范围。

「启用任务」仅在此服务中启用。关掉浏览器或 DSH Desktop 不影响执行，需要本机开机且工作台服务持续运行。每 15 秒检查一次。服务当天在计划时间后重启会补当天已启用的时点，不自动补跑过去日期的调度。非交易日跳过。停用只阻止未来触发，当前分析可在对应会话停止。运行失败需显式「重试」，沿用原定日期，分析失败可复用已保存的选股结果。任务状态和失败摘要保存在 SQLite。

此入口不注册系统任务，不能代替服务进程的启动管理。不要再用 M5 的 `schedule enable` 为同一选股计划重复调度。

### 模型与服务

**切换模型**。打开[模型与服务页面](http://127.0.0.1:8765/#settings)。已绑定桌面 GPT 时，可用「添加 GPT」登记同一账户有权限访问的型号，按提供方说明填写模型 ID、上下文和输出上限。页面只接受公开参数。登记成功仅表示本机配置已保存。点击模型旁的「测试连接」并确认才会发送固定短句，可能计费。此测试不带会话、研究资料、Skill 或工具。

| 使用场景 | 如何确定模型 |
| --- | --- |
| 通用对话、股票分析、策略研究 | 为每个角色保存默认模型，或在输入框手动指定。由个股追踪发起讨论用股票分析默认值，由策略或实验记录发起用策略研究默认值。发送前可核对输入框显示的型号 |
| 已有会话 | 始终沿用原模型。切换角色或模型时确认新开会话，保留当前输入草稿，不转发原会话历史与关联资料。M14 及以前的会话缺少模型标识，需要新开会话 |
| 定时任务 | 启用后续分析时默认采用定时任务模型，可逐个选择。创建后修改需先停用并等待执行结束。重试沿用原执行记录的模型。旧任务未绑定或原模型不可用时，重新指定后发起新执行 |

**其他提供方与费率**。先在独立 DSH 目录配置提供方，再按需创建本机 `data/models.json` 并重启后端。以下名称和单价仅示范格式，请换成实际公开 ID 和自己的美元单价。只登记型号时可同时省略两项费率。

```json
[
  {"provider": "example", "model": "research", "input_rate": 1, "output_rate": 2}
]
```

文件中的其他型号使用独立目录下的凭据。桌面模式下该目录是 `~/.equity-lab-dsh`，独立模式下是 `$EAL_DSH_HOME`。与启动配置的提供方和型号相同的条目仅为其补充费率，保留原凭据来源。文件中不放密钥、网关或路径。首次使用时，四个角色默认沿用启动模型。仅有清单时请手动选择。已保存的默认值失效时请重新选择，系统不会改用列表第一项。

**用量与费用**。页面展示最近 100 轮，含定时分析和连接测试。耗时覆盖整轮请求，包括工具和审批等待。当前 DSH SDK 不提供实付账单。估算美元费用为 `(输入 Token × 输入单价 + 输出 Token × 输出单价) / 1,000,000`，输入含缓存用量，未扣缓存折扣。用量或费率缺失时显示「—」，合计只包含已知数值。偏好与用量摘要保存在本机 `data/lab.sqlite3`，用量记录不保存问题、回答或凭据。

**服务状态**。「本地服务已连接」表示浏览器能访问本机后端。DSH 命令是否存在、调度器是否运行、模型上次响应及行情源上次检查分别显示。刷新状态只查本机。点击「检查行情源」才会为此检查查询 `600519.SH` 的公开快照，单一来源或异时快照需复核。模型与行情状态是当前进程的最近结果，重启后需重新检查。

#### macOS 后台运行

先按[启动工作台](#启动工作台)准备依赖并构建前端。若已前台运行，先等当前研究结束，在原终端停止前台进程。后台命令只管理本仓库的服务，不接管其他进程。页面「管理后台服务」可复制命令，实际操作在项目根目录执行。

```sh
.venv/bin/python -B -m equity_agent_lab.workbench.service status
.venv/bin/python -B -m equity_agent_lab.workbench.service start
```

| 将末尾动作换为 | 效果 |
| --- | --- |
| `stop`、`restart` | 停止或重启后台服务，会中断执行中的会话与任务。停止不改变登录自启设置 |
| `enable`、`disable` | 安装或移除当前用户的 LaunchAgent，影响下次登录，当前进程保持原状。实际启动还取决于 macOS 后台项目权限 |
| `configure` | 按当前终端环境重设后台启动配置。先执行 `disable` 和 `stop`，重设后再按需启动或启用登录自启 |

首次配置后台服务会把允许的启动选项和本机路径存入被 Git 忽略的 `data/workbench-launch.json`，不复制密钥。切回桌面模式前请在该终端执行 `unset EAL_DSH_ENABLED EAL_DSH_HOME EAL_DSH_PROVIDER EAL_DSH_MODEL`，然后按上表重设后台配置。前台启动直接使用当前终端环境。

#### DSH 运行时和可选桌面扩展

**复用 DSH Desktop 已配置的 GPT** 适用于 `openai` 官方路由、使用 DSH 本地命名引用 `OPENAI_API_KEY` 的场景。请先确认桌面端该路由可用。项目内被忽略的 `data/desktop-gpt.json` 仅保存所选模型的 `id`、`contextWindow`、`maxTokens` 三项公开参数，后两项是正整数。此文件存在且未设置 `EAL_DSH_ENABLED` 时，正常启动工作台即可使用所选 GPT。输入框旁显示绑定的模型 ID。

桌面 GPT 凭据由 DSH 管理，保留在项目外的 `~/.dsh/.credentials.yaml`。每次请求由[只读适配器](integrations/dsh/desktop-gpt.mjs) 在 DSH 进程内按[凭据引用规则](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/llm/llm-pi-ai/README.zh.md)解析这一项。它拒绝写回、其他引用和账户记录。工作台使用 `~/.equity-lab-dsh` 管理会话，不加载桌面端的插件和历史。模型调用按该 API 账户计费。该方式不适用于自定义网关或 ChatGPT 订阅登录。

桌面绑定的 `id` 须符合 `gpt-*` 格式。仅在 Desktop 修改默认型号不会改变工作台绑定。更新启动配置文件后需重启后端，页面添加和切换型号即时生效。前台启动前设 `EAL_DSH_ENABLED=0` 可禁用全部模型。设为 `1` 则使用下述独立配置。

工作台按本机 DSH 0.3.0-rc.2 的 `sdk-preset` 协议接入。使用独立目录和明确指定的路由，默认不发模型请求。若已在专用目录配置 DSH 提供方凭据，在启动服务的同一终端设置以下变量。示例中的两个 ID 请填入该目录已经配置的值。

```sh
export EAL_DSH_HOME="$HOME/.equity-lab-dsh"
mkdir -p -m 700 "$EAL_DSH_HOME"
export EAL_DSH_PROVIDER='<已配置的提供方 ID>'
export EAL_DSH_MODEL='<对应的模型 ID>'
export EAL_DSH_ENABLED=1
.venv/bin/python -B -m equity_agent_lab.workbench
```

子进程将 HOME 和 DSH_HOME 指向这个目录。使用 DSH 本地凭据插件时配置文件是 `$EAL_DSH_HOME/.credentials.yaml`，应由 DSH 管理。只创建空目录不会获得模型权限。不要把 Desktop 配置复制进项目。可用 `EAL_DSH_BIN` 指定可信的 DSH 可执行文件。未配置模型时，策略和模拟等确定性页面可单独运行。

服务持续运行时，页面通过 `/api/bootstrap` 建立连接，加载 `/api/sessions` 和 `/api/models`，随后轮询会话。DSH 子进程仅在需要时启动。

[研究预设](equity_agent_lab/workbench/preset.py)每轮生成临时补丁。[原生 Hook](integrations/dsh/research-policy.mjs)核对两个项目 Skill、已链接的个人 Skill、权限与工具清单。不匹配时停止。上表的四个工具及 `records`、`replay`、`sample` 共七项只读工具按参数白名单自动执行，后两项仅用于合成验证。预设禁止任意命令、任意网址、文件读写与交易。保留默认 Loop，不要把桌面控制扩展挂到研究助手。

桌面控制是可选能力。服务启动前另设 `EAL_DESKTOP_ENABLED=1`，在 DSH Desktop 的 MCP 设置中增加一个 stdio 服务。用下面命令打印配置，把输出中 `insert[0].config` 的服务名、命令、参数和工作目录填入对应字段。无需重建工作台会话。

```sh
.venv/bin/python -B -m equity_agent_lab.workbench.desktop
```

支持补丁覆盖的 DSH 宿主也可生成独立文件，再作为额外的 `--patch` 加载。以下命令只管理该文件，不能自动改动 Electron 内部的设置。

```sh
mkdir -p data
.venv/bin/python -B -m equity_agent_lab.workbench.desktop install "$PWD/data/equity-desktop.patch.yml"
# 从宿主移除对应覆盖项后回滚
.venv/bin/python -B -m equity_agent_lab.workbench.desktop rollback "$PWD/data/equity-desktop.patch.yml"
```

在聊天页面点击「交给桌面端」，桌面工具可列出已移交会话、查询状态、发送、停止或交还。工作台仍能观察，点击「工作台接手」后才可继续操作及审批。每次接手都会更换控制版本，旧请求失效。关闭扩展时先在 Desktop 移除该项，取消 `EAL_DESKTOP_ENABLED` 并重启工作台。所有桌面授权在服务重启时失效。插件只使用当前进程的本地令牌，文件位于 `data/desktop.token`，勿复制或共享。

桌面控制扩展的离线验收使用隔离 DSH、固定回复适配器、真实浏览器和临时 MCP 服务。Electron 的 desktop profile 由应用独占，测试不会修改用户 GUI 设置或调用外部付费模型。M14 的工作台实股验证另行使用已配置的模型，详见[验收记录](docs/acceptance.md#m14--自主股票研究)。

安装工作台依赖后，可用 `.venv/bin/python -B scripts/verify_dsh.py` 验证本机 DSH 集成。测试会在 macOS 沙箱中禁用网络，使用固定回复，不需要模型密钥。

## 快速开始

### 1. 离线验证

在仓库根目录运行。Python 3.9+ 即可，无需安装第三方包、登录 DSH 或配置行情密钥。

```sh
python3 -B -m equity_agent_lab summarize < examples/synthetic.json
python3 -B -m equity_agent_lab backtest --strategy strategies/three-down.json --stdin < examples/backtest.json
python3 -B -m equity_agent_lab screen --plan examples/screen.json --stdin < examples/research.json
python3 -B -m equity_agent_lab run --job examples/jobs/review.json
mkdir -p tmp
TMPDIR="$PWD/tmp" python3 -B -m unittest discover -s tests -v
```

[合成样本](examples/synthetic.json) 中的四个收盘价依次为 100、120、90、110。首尾涨幅为 **10%**，从此前峰值 120 跌至 90 的最大回撤幅度为 **25%**。输出字段 `return_pct` 和 `max_drawdown_pct` 分别为 `10.0` 和 `25.0`。这两个数只描述标的价格路径，未模拟交易。

默认只向标准输出写 JSON。需要留档时显式加 `--save`。

```sh
python3 -B -m equity_agent_lab summarize --save < examples/synthetic.json
```

结果保存在 `results/close-summary-v1-<输入指纹>.json`。相同输入重复执行复用同一份结果，遇到内容不同的同名文件会停止并保留原文件。

### 2. 可选的 DSH 项目 Skill 调试

按 [DSH 官方说明](https://github.com/deepseek-ai/deepseek-harness/blob/master/apps/cli/README.md) 安装并配置本机运行时和模型凭据。本项目按 DSH `0.3.0-rc.1` 的目录约定组织。从仓库根目录启动以发现项目 Skill，凭据保留在项目外。

```sh
dsh --version
dsh headless --help
dsh web
```

`dsh web` 打开 DSH 自带的通用会话页，仅用于调试当前的 Skill。在该界面选择支持项目文件和 Skill 的 **Standard** 模式，并将工作目录设为本仓库。也可以从终端直接发起单次任务。下列命令会调用相应配置中的模型。

```sh
dsh headless "使用 strategy-research，把连续下跌三天后买入、持有五天的想法写成实验方案。列出成交假设和样本外验证办法，暂不取数。"
dsh headless "使用 stock-analysis，运行仓库的合成样例，解释最大回撤发生在哪一段，说明还缺哪些公司研究证据。不要联网取数或保存结果。"
```

### 3. 可选接入个人投资 Skill

仓库自带两个项目 Skill。已有完整的本机 `investing-*` 系列时，可在支持软链接的系统中运行以下命令。

```sh
python3 -B scripts/link_investing.py
```

脚本默认查找 `~/agent-skills/personal/investing/`，也可以用 `--source` 指定包含下表六个目录的可信目录。全部通过检查后才在 `.dsh/skills/` 创建本地链接。脚本可重复运行，不覆盖冲突条目，不复制个人脚本和历史资料。新克隆的仓库需在本机重新链接。详见 [DSH 的 Skill 发现规则](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/skills.md)。

| 独立 Skill | 在研究中的用途 |
| --- | --- |
| `investing-market-data` | 核实行情时点、历史复权口径、财务字段和公告原件 |
| `investing-company-research` | 财报精读、公司研究、经营事件复核 |
| `investing-industry-research` | 产业链、供需、同业和竞争格局 |
| `investing-valuation` | 检查模型适用性，按需复算 DCF、EPV 和股东穿透回报 |
| `investing-options` | 涉及期权时分析组合损益与对冲风险 |
| `investing-commodity-futures` | 涉及上游商品时研究合约、周期和成本传导 |

集合目录只做分类。每个扩展提供各自的研究方法，实际可取的数据取决于可用工具。未链接个人扩展时，工作台仍可用两个项目 Skill 和内置只读工具。运行 `.venv/bin/python -B scripts/verify_dsh.py` 可以在支持 sandbox-exec 的 macOS 上断网核对实际 Skill 加载、工具替身和续聊。

## 策略定义与回测

从[连跌三天策略](strategies/three-down.json)开始。它在收盘后判断连续三天下跌，下一可交易日开盘尝试用一半现金买入。买入当日记为持仓第 1 日，第 5 个可交易日收盘发出卖出信号，下一可交易日开盘尝试全部卖出。每次只持有一只股票，不加仓、不做空。

### 运行一次实验

```sh
# 离线复核逐笔委托与每日账户
python3 -B -m equity_agent_lab backtest --strategy strategies/three-down.json \
  --stdin --details < examples/backtest.json

# 通过 M1 在线获取日线，默认只输出结果摘要
python3 -B -m equity_agent_lab backtest --strategy strategies/three-down.json \
  --symbol 000001.SZ --start 2026-10-01 --end 2026-12-14
```

`--stdin` 接受 M1 的完整日线 JSON，不能使用只含收盘价的 `--format series`。DSH 可以直接使用 `--symbol`，无需把行情传给模型。额外指定 `--save` 才会在 `results/daily-long-v1-<运行指纹>.json` 保存策略、输入指纹、区间、费用与收益摘要、委托明细及期末未成交信号。每日账户只供 `--details` 或 Python 查看。行情、抓取时间与原始响应不写入结果文件。

Python 可复用同一引擎，直接传入 M1 的返回值。输入指纹取决于标准化日线、来源、证券和停牌日期。启用市场过滤时还包括指数代码、来源和对齐后的每日点位。运行指纹额外包含引擎版本与完整策略，改参数即产生新的实验记录。

```python
import json
from pathlib import Path
from equity_agent_lab.backtest import run_backtest
from equity_agent_lab.market import get_history

strategy = json.loads(Path("strategies/three-down.json").read_text(encoding="utf-8"))
history = get_history("000001.SZ", "2026-10-01", "2026-12-14", adjustment="none")
result = run_backtest(strategy, history)
print(result["metrics"])
```

### 用合成样本验算

[合成日线](examples/backtest.json) 的初始资金为 10,000 元，仓位预算为 50%。1 月 9 日收盘触发买入，1 月 16 日收盘触发卖出。示例中的费率仅供验证。

| 模拟日期 | 操作 | 成交价 × 数量 | 佣金 | 过户费 | 卖出税 | 成交后现金 | 持仓 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2025-01-10 | 买入 | 10.01 × 400 | 5.00 | 0.04 | 0 | 5,990.96 | 400 股 |
| 2025-01-17 | 卖出 | 10.99 × 400 | 5.00 | 0.04 | 2.20 | 10,379.72 | 0 股 |

净收益 **379.72 元**，收益率 **3.7972%**。买入日收盘权益为 5,990.96 + 400 × 9.80 = 9,910.96 元，相对初始资金回撤 **0.8904%**，也是样本内最大回撤。成交价已包含 8 元滑点，另外扣除的费用合计 12.28 元。

### 编写自己的策略

复制示例 JSON，修改 `name` 和正整数 `version`。原有格式 1 和组件格式 2 均可使用以下规则。策略只接受声明式字段，拒绝未知字段和可执行表达式。入场条件**全部满足**才买入，退出条件**任一满足**就卖出，两组各至少一项。

| 位置 | 字段示例 | 触发规则 |
| --- | --- | --- |
| 入场 | `"consecutive_down": 3` | 最近 3 次收盘变化均为负，至少需要 4 个收盘价 |
| 入场 | `"rsi_below": {"period": 14, "threshold": 30}` | 最近 14 次变动的上涨总额占绝对变动总额的百分比严格低于 30，平盘窗口取 50，使用简单窗口 |
| 入场 | `"sma_cross_above": {"fast": 5, "slow": 20}` | 前日快均线不高于慢均线，今日严格上穿 |
| 退出 | `"holding_days": 5` | 持有至少 5 个有效交易日 |
| 退出 | `"sma_cross_below": {"fast": 5, "slow": 20}` | 前日快均线不低于慢均线，今日严格下穿 |

区间开始时空仓，指标只使用区间内截至当天的有效收盘价，历史不足时对应条件不触发。`initial_cash` 单位为元，`position_pct` 是包含买入费用的可用现金百分比，范围为 (0, 100]。`costs` 必须显式给出双向佣金 `commission_bps`、最低佣金 `minimum_commission`（元/笔）、卖出税 `sell_tax_bps`、双向过户费 `transfer_bps` 和单边不利滑点 `slippage_bps`。1 bp = 0.01%，按实验固定费率计算，不自动套用历史税费变化。价格及各项费用逐项四舍五入到分。

### 策略组件化

`schema_version` 表示声明格式，`version` 表示同名策略的第几版。工作台把新建和修订的策略保存为格式 2。已有格式 1 仍按原定义复算，原版不会被覆盖。用旧版起草时，新增过滤和风控默认留空，停牌或零量默认顺延。完整字段见[组件策略示例](strategies/component-demo.json)。

| 组件 | 声明字段 | 生效规则 |
| --- | --- | --- |
| 市场环境 | `market.index`、`above_sma` | 指数收盘必须严格高于含当日的 N 日均线，N 至少为 2。历史不足或恰好相等时不开仓 |
| 股票池 | `universe.source`、`known_on`、`symbols` | 固定有来源和可得日的沪深股票名单。单股须在首个交易日已知，前向模拟须在启用日已知。组合的选股日有效成员均须在各候选名单内 |
| 因子 | `factors.lookback`、`min_pct`、`max_pct` | 按最近 N 个有效交易日的含息动量过滤，至少填一个界限，包含边界。用当日收盘价加窗口内收到的每股现金分红，除以 N 日前收盘价后减 1，再换算成百分比。跳过停牌和零量日 |
| 入场 | `entry` | 只有空仓且通过市场和动量过滤后，才按连跌、RSI、均线上穿条件判断是否买入 |
| 退出 | `exit` | 持有期满或均线下穿可以触发卖出。市场过滤仅控制开仓 |
| 仓位 | `initial_cash`、`position_pct` | 每个标的独立计算资金与买入预算，预算包括买入费用 |
| 风控 | `risk.stop_loss_pct`、`take_profit_pct`、`max_position_pct` | 止损、止盈填正数，按买入成交价和收盘价计算，包含买入日之后的每股现金分红，不扣手续费。触及阈值时优先于普通退出，只发一笔卖单。仓位上限约束买入预算 |
| 成交 | `execution.timing`、`on_blocked`、`costs` | 固定 `next_open`，收盘触发后在下一交易日开盘尝试成交。停牌或零量可选 `defer` 顺延或 `cancel` 取消。费用和滑点沿用格式 1 的计算规则 |

格式 2 要显式给出全部组件。`market`、`universe`、`factors`、`risk` 可分别用 `{}` 停用。目标仓位高于上限、连跌覆盖整个慢均线窗口却要求快线上穿、同一窗口要求非负动量且 RSI 低于 50 等已知冲突会被拒绝。通过校验仍可能没有交易信号。止损和止盈阈值只触发委托，实际成交价还受次日跳空、滑点及限价影响。订单 `trigger` 标明入场、普通退出、止盈或止损，`metrics.cancellations` 单列取消次数。

**单股验证**可在「历史验证」选择「单股回测」和「合成样本」。示例股票为 `600001.SH`，配套[合成指数](examples/component-index.json)为 `000300.SH`。以下命令将两个文件在内存中合并后运行。

```sh
python3 -B -c 'import json
with open("examples/backtest.json") as stock, open("examples/component-index.json") as index:
    print(json.dumps(dict(json.load(stock), benchmark=json.load(index))))' |
  python3 -B -m equity_agent_lab backtest --strategy strategies/component-demo.json --stdin --details
```

合成样本中，1 月 9 日收盘同时满足指数、动量和连跌条件，次日以 10.01 元买入 400 股。1 月 15 日收盘触发 3% 止盈，1 月 16 日以 10.38 元卖出。扣除 12.16 元费用，期末权益 10,135.84 元。这个例子用于核对成交计算。

**指数与组合验证**沿用下文的四个基准。在线单股回测和前向模拟按需获取指数，离线单股通过日线顶层的 `benchmark` 或 Python 的 `benchmark=` 参数二选一提供，日期必须与个股逐日对齐。组合验证沿用历史选股计划，先筛选和排名，再让每份候选策略按日判断入场。指数过滤要求与组合基准一致，从选股日开始积累均线，样本外沿用已知指数历史。含格式 2 的组合会核对整个选股池、使用的财报和指数，不能混用标注为合成和真实的数据。

### 成交与风险边界

- **时序**。先处理上次收盘的信号，再用当日收盘价计入权益和生成信号。撮合只取开盘价和当时适用的限价。遵守 T+1，买入当日不卖。期末持仓按最后有效收盘价计值，不强制卖出，未执行指令留在 `pending`。胜率只统计已平仓交易，无平仓记录时为空。
- **数量与限价**。主板和创业板按 100 股整数倍买入，科创板从 200 股起按 1 股递增。普通交易日按前收减现金分红后的参考价推算，主板 10%，科创板 20%，创业板从 2020-08-24 起由 10% 调整到 20%。可在逐日输入中同时给出 `limit_up` 与 `limit_down` 覆盖推算。规则参考[上交所交易规则](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml)、[深交所交易规则](https://docs.static.szse.cn/www/lawrules/rule/stock/trade/W020260424690713155663.pdf)和[创业板过渡安排](https://www.szse.cn/aboutus/trends/conference/t20200821_580925.html)。
- **保守撮合**。开盘涨停不买、跌停不卖。触板拒单或资金不足后指令失效，要再次满足条件才会生成新信号。拒单原因见 `metrics.rejection_reasons`。订单按一次汇总成交模拟，不处理盘口排队、流动性容量、分拆订单和逐笔最低佣金。上市初期、重新上市、历史风险警示等特殊状态不能仅靠普通限价推断。
- **停牌与缺口**。在线输入沿用 M1 交易日历，离线输入依赖提供方的完整性标记。缺行默认中止。独立核实后可逐日传 `--suspended YYYY-MM-DD` 或 Python 的 `suspended_dates=[...]`，须与 `missing_dates` 完全一致。确认停牌或零量日冻结持仓天数和权益，格式 1 的委托顺延，格式 2 按成交规则顺延或取消，不补造行情。
- **公司行为**。只用不复权成交价。腾讯日线能明确解析的纯现金分红记为 `cash_dividend`（元/股），按除息日开盘前向隔夜持仓模拟税前入账。信号序列用收盘价加截至当天的累计每股派息。未模拟实际到账延迟、红利税和再投资。遇到已识别但无法处理的送转、配股等事件会停止。供应商可能漏标事件，尤其东财备用日线没有该信息，跨除权息结果须复核原始公告。

## 多股票选股与样本外验证

`screen` 在指定交易日收盘后给出排名。`validate` 用同一套规则选股，比较候选策略，最后只对胜出策略做一次样本外检验。先固定股票池、日期、候选策略和基准，再看收益。

### 跑通一个可手算的例子

```sh
python3 -B -m equity_agent_lab screen --plan examples/screen.json --stdin < examples/research.json

python3 -B -m equity_agent_lab validate --plan examples/screen.json \
  --strategy strategies/one-down.json --strategy strategies/three-down.json \
  --train-end 2025-01-17 --end 2025-01-24 --benchmark 000300.SH \
  --stdin < examples/research.json
```

[选股配置](examples/screen.json) 使用演示名单。[离线输入](examples/research.json) 中的价格、成交量和指数均为合成数据，与代码所指公司的实际表现无关。1 月 9 日收盘，3 只股票中有 1 只不符合动量上限，另 2 只各分配 10,000 元。训练阶段比较[下跌一天后买入](strategies/one-down.json)与[连跌三天后买入](strategies/three-down.json)。

| 区间 | 策略 | 组合收益 | 基准收益 | 超额收益（百分点） |
| --- | --- | ---: | ---: | ---: |
| 样本内 1 月 10 日至 17 日 | one-down | −0.34025% | 1% | −1.34025 |
| 样本内 1 月 10 日至 17 日 | three-down | 1.8986% | 1% | 0.8986 |
| 样本外 1 月 20 日至 24 日 | three-down | 0.4548% | −1.980198% | 2.434998 |

样本内胜出策略在第一只股票赚 379.72 元，第二只没有交易，故组合收益为 379.72 ÷ 20,000。样本外重新投入 20,000 元，期末权益 20,090.96 元，含未平仓股票。基准从分界日收盘 101 变为 99。示例用于核算流程，短窗口不足以说明策略有效。

### 配置股票池与因子

- `history_start` 是取数起点，`as_of` 是选股日。股票池 `universe` 要写明来源版本 `source`、资料可得日 `known_on` 和独立核对的应有成员数 `expected_count`。成员从 `since` 起生效，可填 `until` 和 `delisted_on`，截止日均不含当天。有效成员数不符、代码重复或名单晚于选股日都会报错。**历史名单由研究者提供**，程序无法识别名单和预期数量同时遗漏的退市公司。
- `filters` 中每个因子的 `min`、`max` 均含边界，所有条件同时成立才进入排名。用 `{}` 可跳过阈值过滤。`rank_by` 按数组顺序逐级比较，支持 `asc`、`desc`，完全相同按规范证券代码升序。最多取 `top_n` 只，未满时保留实际数量。
- 先看 `unavailable` 和 `excluded`。前者列出缺证或无法评估的股票，存在任意一只即停止验证。后者列出未通过阈值或选股日确认停牌、零量的股票。已核实的停牌缺行写在计划的 `suspended_dates`，如 `{"600036.SH": ["2025-01-10"]}`，须与行情缺口一致。入选后遇到退市且缺少退出结算时停止，不事后删股。

| 因子 | 计算口径 |
| --- | --- |
| `momentum_pct`、`max_drawdown_pct`、`volatility_pct` | 最近 `lookback` 段收益，至少 2 段，需多一个起始收盘价。按一股加区间内累计税前现金分红计算收益、最大回撤幅度和年化波动率，单位为 %。停牌沿用上次估值 |
| `dividend_yield_pct` | 截至选股日近 365 个自然日标记的税前每股派息之和除以收盘价，单位为 %。需足够历史和分红事件，东财备用日线不支持 |
| `weighted_roe_pct`、`basic_eps`、`net_profit_parent`、`revenue` | 指定 `report_period` 的单期累计加权 ROE（%）、基本 EPS（元/股）、归母净利润和营业总收入（元） |
| `pe` | 选股日收盘价除以指定 12 月末年报的正基本 EPS，单位为倍。EPS 非正的股票记为 `nonpositive_eps` 并落选，缺失 EPS 则停止验证。未做滚动四季度或股本调整 |

财务因子要求明确指定季末报告期。披露日和记录更新日都须**早于**选股日，同日因无法判断收盘前是否可见而排除。数据源缺少历史版本时不会用新版倒填。派息标记可能遗漏，财报和分红需回查原件。

### 读懂验证结果

1. `selection` 固定名单，每只入选股票独立按选定的策略版本模拟。每个账户使用策略的 `initial_cash`，组合总资金等于该值乘入选数。账户之间不调拨资金，期间不调仓换股。
2. `training` 统计选股日之后至 `--train-end` 当日的表现。可传一份或多份策略，名称和版本组合须唯一，初始资金、费率与滑点须一致。按未舍入组合收益降序、最大回撤升序、名称和版本升序选优。`winner` 和 `frozen_sha256` 在读取样本外行情前确定。
3. `out_of_sample` 从训练截止日之后到 `--end`，仅运行胜出策略。两个阶段均从空仓和初始资金开始，此前收盘价只用于准备指标和计算分界日信号，最早在下一交易日开盘成交。持仓、待成交委托与盈亏不跨段继承。反复根据样本外结果改策略后，应另留未查看的数据进行独立检验。
4. 两段都用各自前一交易日收盘作为基准起点，要求逐日对齐、分界日点位一致。在线基准来自[中证指数](https://www.csindex.com.cn/)，支持沪深 300（默认 `000300.SH`）、中证 500（`000905.SH`）、中证 1000（`000852.SH`）和上证综指（`000001.SH`）。基准使用价格指数，组合含已识别的税前分红，`excess_return_pp` 为两者区间收益率之差，包含分红口径差异。
5. 波动率与跟踪误差用日收益和日超额收益的样本标准差乘 √252。夏普比率按零无风险利率计算，信息比率使用日超额收益，均按 252 日年化。少于两条收益时波动率及比率为 `null`，分母为零时比率为 `null`。结合 `fills`、`securities` 中的费用、拒单、期末持仓和 `pending` 判断现金占用与成交情况。

### 在线取数与实验留档

将示例命令的 `--stdin < examples/research.json` 换成 `--online` 即可按需查询。在线模式复用当次交易日历，依次获取选股、训练和样本外数据。同一股票分段切换来源时会重新核对原来源的完整区间，来源或已使用的历史发生变化则停止。离线模式依赖输入方提供完整的交易日历 `sessions` 和按标准证券代码索引的 M1 不复权日线 `histories`，使用财务因子时再提供 `financials`。验证还需 `benchmark`，包含选股日收盘和之后每个交易日。离线输入不会触发联网补数。

Python 入口为 `from equity_agent_lab.research import screen, validate`。传入字典后调用 `screen(plan, data=bundle)` 或 `validate(plan, strategies, train_end="2025-01-17", end="2025-01-24", data=bundle)`。省略 `data` 时联网。基准查询可单独调用 `equity_agent_lab.market.get_benchmark(symbol, start, end)`。

只有显式加 `--save` 才会在 `results/` 写入 `screen-v1-<指纹>.json` 或 `holdout-v1-<指纹>.json`。记录保留计划、排名、来源、披露日期、输入指纹和结果摘要。排除逐日行情、指数序列、原始财报和排名中的因子数值。对比同一实验的 `run_sha256` 及分阶段指纹可定位输入修订。

## 候选股票联合研究

`analyze` 接收 `screen` 或 `validate` 的结果，按原排名逐只研究。程序验证选股指纹、名单、日期和证据覆盖，拒绝空名单与存在 `unavailable` 的筛选结果。使用 `validate` 时只读取其中的 `selection`，后续训练成绩、样本外收益和胜出策略均不参与公司判断。指纹能发现记录的意外修改，无法证明原始资料真实。

### 从选股到研究

在仓库根目录运行以下离线示例。所有财报、公告编号、链接、行业范围及估值输入都是测试用合成资料。代码只用于匹配记录，结果不能用于判断真实公司。

```sh
python3 -B -m equity_agent_lab screen --plan examples/screen.json --stdin < examples/research.json |
  python3 -B -m equity_agent_lab analyze --selection - \
    --brief examples/analysis.json --data examples/disclosures.json
```

| 验算 | 在输出中核对 |
| --- | --- |
| 第一家公司 | 营收同比增长 10%，归母净利润增长 15%，比对照公司高 5 个百分点，加权 ROE 同比下降 0.5 个百分点。对照样本仅一家且有更正线索，行业结论待复核 |
| 股利折现 | 假设可持续年度每股股利 0.18 元、长期增速 2%、股权成本 10%，基准情景为 0.18 × 1.02 ÷ (0.10 − 0.02) = 2.295 元/股。股权成本上下变动 1 个百分点，分别得到 2.04 和 2.622857 |
| 第二家公司 | EPS 复核超过 1% 且出现更正公告，保留两条冲突和公告定位，剔除有争议的 EPS，不给出估值 |

**在线跟踪**时，可直接将在线选股结果通过管道传给 `analyze`。下面沿用 2025-01-09 的名单，在 2026-12-14 跟踪两期三季报和新公告。[跟踪配置](examples/analysis-online.json) 没有提供行业组或估值输入，报告会列出相应缺口。跟踪结果不能用来解释此前为何入选。

```sh
python3 -B -m equity_agent_lab screen --plan examples/screen.json --online |
  python3 -B -m equity_agent_lab analyze --selection - --brief examples/analysis-online.json --online
```

**还原选股时点**时，在 Python 中传入在线选股结果 `result`，运行 `analyze(result, {"schema_version": 1, "period": "2024-09-30", "event_start": "2024-10-01"})`。省略 `as_of` 即沿用选股日。若东财当前记录在此之后更新，结果会标记 `partial` 或冲突并列出缺口。需查当时公开的原件，不能用跟踪日资料倒填。

`--selection` 也接受已保存的 M3 结果文件。`--brief` 指向研究配置。`--data` 和 `--online` 必须二选一。三个文件参数中至多一个可写作 `-`，表示从标准输入读取。已有选股结果文件时，含实测财务数值的配置可通过 `--brief -` 在内存中传递。禁止将合成名单与在线披露混用。

Python 入口为 `from equity_agent_lab.analysis import analyze`，调用 `analyze(result, brief, data=bundle)`。省略 `data` 时按需查询 M1。离线输入见[合成披露样本](examples/disclosures.json)，`financials[证券代码][报告期]` 为 M1 单期财务摘要，`announcements[证券代码]` 为完整查询窗口的 M1 公告索引。缺数据不会自动联网。

### 证据与研究日期

[研究配置示例](examples/analysis.json) 使用 `schema_version: 1`。最少指定 `period`（本期自然季末）和 `event_start`（公告窗口起点）。`synthetic: true` 只用于合成数据。默认研究日 `as_of` 为选股日，可显式指定更晚日期做跟踪。**财报披露和版本更新、公告及补充依据都必须早于研究日**，避免将当日收盘后发布的资料提前纳入。跟踪研究保留原名单和原选股日，新证据只能影响跟踪结论。

| 配置或输出 | 处理规则 |
| --- | --- |
| `financials` | 按同一证券、币种、报表字段和单位对齐本期及上年同期。营收、归母净利润、基本 EPS 按年初至期末累计口径比较，基期非正不算普通增速。加权 ROE 只比较同期百分点变化。保留来源、字段、披露和更新日、输入指纹 |
| `checks` | 可补充外部复核数，每个代码、期间、指标一条。须给出 M1 单位、原件版本日期和定位。差异以 M1 数值绝对值为分母，超过 1% 或一方为零另一方非零时停用该字段，保留冲突，不取平均。容差内也需核实来源独立性 |
| `industries` | 显式给出行业名、业务与地区等比较范围、企业类型、成员和带日期的来源。按组内其他公司中位数比较营收增速、归母利润增速及 ROE 变化，差值单位为百分点。某个指标有同业缺数时跳过该项。额外同业只取财报，记录在 `peer_financials`，不会加入候选名单 |
| `disclosures` | 按巨潮公告标题区分正式报告、摘要、预告、快报、更正、分红、诉讼和监管线索。每条附日期、编号、原件定位、影响假设、反证与复核事项。索引截断或缺失会提示。须读原件后才能确认事项进展和财务影响 |
| `valuations` | 按入选证券标准代码提供事实和假设，缺少本期财报、企业类型、适用模型或来源时留空。财务复核冲突或更正线索未解决时暂停该公司估值 |

### 选择适用的估值模型

只处理同一报告期的人民币输入。企业类型来自行业分组，须先核实。两种模型都要求 `currency`、`period`、`terminal_growth_pct`、`sensitivity_pp` 和 `sources`。分别用 `facts`、`discount`、`growth` 记录版本日期 `date` 和可复查的原件或推算位置 `locator`。百分数填 10 表示 10%。不提供默认增长率或资本成本。

- **两阶段 DCF**（`model=dcf`）要求 `non_financial` 和正的近十二个月企业自由现金流 `fcff_ttm`。显性期按 `growth_pct` 增长 `years` 年，以 `wacc_pct` 折现，加入折现后的永续终值，再扣除 `net_debt` 和 `minority_interest`，除以 `shares`。金额用元、股数用股，另报终值现值占比。参见 [Damodaran 的企业估值讲义](https://pages.stern.nyu.edu/~adamodar/pdfiles/eqnotes/valpacket1spr24.pdf#page=18)。
- **稳定增长 DDM**（`model=ddm`）适用于已核实稳定派息的企业。需提供正的年度每股普通股股利 `dividend_per_share`、明确的 `sustainable: true` 和股权成本 `ke_pct`。用下一年股利除以股权成本与永续增速之差。参见 [Gordon 增长模型](https://pages.stern.nyu.edu/~adamodar/pdfiles/valn2ed/ch13.pdf#page=2)。

三档情景只改变折现率，每档折现率都须大于零且高于永续增速。结果用于敏感性分析，不能证明假设成立。输出保留来源、关键假设和失效条件。模型演算，非预测，不构成投资建议。

### 交给股票分析 Agent

先读 `companies` 内的 `status`、`conflicts` 和 `gaps`。有未决冲突时为 `conflict`，缺证时为 `partial`，其余为 `review_required`，均需核对原件。按 `financials.evidence`、同业代码、公告链接及模型来源追溯判断。将反证、替代解释和失效条件随结论一起交付。自动分析覆盖财务摘要、指定同业和公告线索，完整财报精读、产业链归因和模型适用性复核由 [stock-analysis](.agents/skills/stock-analysis/SKILL.md) 按证据继续完成。

默认只输出 JSON。显式使用 `--save` 才在 `results/joint-review-v1-<指纹>.json` 留档。保存筛选依据、日期、计算结果、来源定位、假设、问题及指纹，去掉原始报表数值、公告标题与全文、因子原值和估值事实输入。

## 周期执行与历史比较

`run` 只计算一次，`schedule` 负责在指定时间调用同一条 `run` 命令。两者调用现有 Python 研究引擎，不调用模型、不下单、不外发。项目默认不安装调度，也不保存结果。使用 Python 3.9+ 可运行任务、查历史、做比较和预览配置。实际启停定时任务需要 macOS 图形登录会话。

### 先运行一次

从仓库根目录执行。前两条用合成数据，第三条联网做最近一次收盘选股。

```sh
python3 -B -m equity_agent_lab run --job examples/jobs/holdout.json
python3 -B -m equity_agent_lab run --job examples/jobs/review.json
python3 -B -m equity_agent_lab run --job examples/jobs/daily-screen.json
```

[样本外验证任务](examples/jobs/holdout.json) 应选出 `three-down`，样本外收益为 0.4548%。[联合研究任务](examples/jobs/review.json) 会在内存中先选股再分析，第一家公司需复核，第二家有冲突。只返回最终研究记录，不另存中间名单。在线示例沿用演示股票池，实际使用前应替换成相应日期已核对的名单。

### 编写任务配置

任务为声明式 JSON，指定 `schema_version: 1`、`command`、`source`。文件路径相对于**任务 JSON 所在目录**，也支持绝对路径。研究结果统一放在**启动命令所在目录**的 `results/`。不接收命令字符串、标准输入或凭据。个人任务可放在 Git 忽略的 `data/`，其中只引用所需配置。不要为调度另建行情缓存。

| command | source 为 offline | source 为 online |
| --- | --- | --- |
| `summarize` | `data` 指向收盘序列 | `symbol`、`start`、`end`，取不复权日线 |
| `backtest` | `strategy` 和 `data`（M1 不复权日线） | `strategy`、`symbol`、`start`、`end`。两种模式都可指定已核实的 `suspended_dates` |
| `screen` | `plan` 和 `data`（M3 离线输入） | `plan` |
| `validate` | `plan`、`data`、`strategies` 路径数组、`train_end`、`end`，可选 `benchmark` | 同左，去掉 `data` |
| `analyze` | `brief`、`disclosures`（M4 离线输入）和已保存的 `selection`，也可用 `plan` 加 `data` 替代 `selection` | `brief` 和 `selection` 或 `plan`。前者跟踪原名单，后者重新选股 |

默认 `date_mode` 为 `fixed`，日期来自任务或引用的配置。只有显式指定 `source: "online"` 才会请求公网。[每日选股任务](examples/jobs/daily-screen.json) 使用 `date_mode: "latest_close"`。它以北京时间 15:30 为当日日线可用分界，在深交所日历中找最近已收盘交易日。盘中、周末及休市日使用最近已完成的交易日，日历不可用时停止。

- 回测、价格摘要和样本外验证在该模式下省略 `end`。只有结束日会向后延展，原始策略、起点、选股日和训练分界保持不变。验证仍会复算训练段；若 `training_changed` 为真，应先核实历史修订或配置变化。
- 选股更新 `as_of`。可用 `window_days` 覆盖取数起点，按含截止日的自然日数计算，至少 2 天。它与因子使用的交易日窗口 `lookback` 不同，需留足节假日和预热天数。
- 联合研究更新研究日。提供 `plan` 时同步更新选股日，可指定 `window_days`。提供 `selection` 时保留历史名单和选股日。报告期、公告起点、行业组和估值假设均不自动推断，跨期后需重新核实。任务不会修改原始配置。

### 预览与启停

先预览并核对 `ProgramArguments`、`WorkingDirectory` 和 `StartCalendarInterval`。预览只在本地检查任务及其引用，既不取数也不注册服务。

```sh
python3 -B -m equity_agent_lab schedule preview --job examples/jobs/daily-screen.json --at 16:10 --save
```

以下是独立的管理操作。**仅在明确需要定时运行时执行 enable**。时间按 macOS 本机时区解释。省略 `--weekday` 表示每天，指定 1 至 7 分别为周一至周日。示例中的 `--save` 授权每次触发时留档，未指定时不写结果，后台标准输出和错误流均不落盘。

```sh
# 注册每天 16:10 执行的用户任务
python3 -B -m equity_agent_lab schedule enable --job examples/jobs/daily-screen.json --at 16:10 --save

# 查询安装、加载、保存设置和可获取的最近退出码
python3 -B -m equity_agent_lab schedule status --job examples/jobs/daily-screen.json

# 停用并移除该任务的配置，保留历史结果
python3 -B -m equity_agent_lab schedule disable --job examples/jobs/daily-screen.json
```

调度使用 [Apple 的 launchd 日历触发机制](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/ScheduledJobs.html)。安装位置为 `~/Library/LaunchAgents/local.equity-agent-lab.<标识>.plist`。同一工作目录和任务路径对应同一标识。相同配置重复启用或停用不会产生副本。改时间、保存设置或移动项目、解释器、任务文件之前，先从原环境停用旧配置。任务每次读取当前 JSON，休眠或关机可能影响执行时间，不逐日补跑错过的研究。

### 回看、比较与故障定位

```sh
python3 -B -m equity_agent_lab run --job examples/jobs/holdout.json --save
python3 -B -m equity_agent_lab history --limit 10
python3 -B -m equity_agent_lab history --method holdout-v1
python3 -B -m equity_agent_lab history --method failure-v1
```

`history` 直接读取已有手动和周期任务的结果，按文件修改时间从新到旧列出。可用 `--method` 筛选 `close-summary-v1`、`daily-long-v1`、`screen-v1`、`holdout-v1`、`joint-review-v1` 或 `failure-v1`。读取失败或校验不符的文件列在 `invalid`。把下面的变量替换为列表中的完整 `id` 或至少 8 位的唯一前缀。

```sh
python3 -B -m equity_agent_lab history "$BEFORE_ID"
python3 -B -m equity_agent_lab compare "$BEFORE_ID" "$AFTER_ID"
```

比较只读本地同类记录，差值为后值减前值，`pp` 表示百分点，缺失值不当作零。单股核对收益、回撤和成本。选股显示入选、移出、排名和证据变化。验证区分训练指纹和样本外表现，更换基准时省略依赖该基准的差值。联合研究按代码对齐公司，核对财报、同业差距、公告、冲突与估值。期间、同业范围或估值假设不可比时会明确提示并跳过相应差值。

`run` 的退出码 0 表示完成计算，仍须查看研究警告和冲突。退出码 1 表示有输出但存在不可评估成员、缺少同期财报或公告索引获取失败、截断。配置、取数、计算或保存报错时退出码为 2，并指出出错阶段。启用 `--save` 后，无法完成计算的任务在结果目录可写时保存最小失败摘要，同一任务、上海日期、阶段和原因只留一份。保存阶段失败时检查权限、磁盘、同名冲突和硬链接支持。后台无法获取最近退出码时 `last_exit_code` 为 `null`，可用同一 `run` 命令前台复现。

相同输入产生相同研究记录时复用原文件，修改时间不变。同名内容冲突时保留原文件。结果先在 `tmp/` 下写完，再用硬链接原子发布，文件系统须支持硬链接。若外接盘等情况导致目标与项目跨文件系统，硬链接必须在目标卷内完成，此时仅原子写入步骤会在目标目录创建独立暂存目录，结束即清理。原始行情、财务表、公告全文和模型凭据不进入日志或结果。回看时会核对文件名、方法及可重算的指纹。价格摘要和单股回测的指纹只覆盖原始输入或输入与策略，无法据此验证所有输出数字。

Python 接口位于 `equity_agent_lab.periodic`。使用 `run_job(path)` 运行一次，传入 `directory=Path("results")` 才会保存。用 `list_records()`、`read_record(identifier)` 和 `compare_records(before, after)` 查询与比较。

## 统一数据查询

在仓库根目录使用 `python3 -B -m equity_agent_lab query`。四个子命令直接访问公开 HTTPS 接口，无需本机个人 Skill 或模型。支持沪深 A 股普通股，`600519`、`sh600519`、`600519.SH` 统一为 `600519.SH`。裸代码 `000001` 表示深市个股。指数、ETF、北交所、港美股等暂不在本接口范围内。

| 子命令 | 返回内容 | 来源与限制 |
| --- | --- | --- |
| `quote` | 最新价、昨收、开高低、涨跌幅、成交量（手）、交易状态、各源时间 | 腾讯和新浪分别取快照，保留两源中通过校验且较新的一份 |
| `history` | 日期升序的开高低收、成交量（手）、缺失交易日 | 腾讯分段查询，网络异常或复权标记缺失时整段切换东方财富，不混拼 |
| `financials` | 营业总收入、归母净利润、加权 ROE、基本 EPS，含单位和原字段 | 东方财富 F10 单期累计摘要，缺值保留 `null`，关键结论需核对正式披露 |
| `announcements` | 公告编号、日期、标题、巨潮原件或详情页链接 | 巨潮资讯按证券机构编号和日期检索，按 ID 去重，仅定位原件 |

以下日期是固定示例。区间包含起止日，使用上海时间。命令默认把结构化 JSON 发往标准输出，不创建文件。

```sh
python3 -B -m equity_agent_lab query quote 600519.SH
python3 -B -m equity_agent_lab query financials 600519 --period 2025-12-31 --as-of 2026-12-15
python3 -B -m equity_agent_lab query announcements sz000001 --start 2026-03-01 --end 2026-04-30 --keyword 年度报告
```

只需区间统计时，使用管道把日线传给计算命令。这样原始序列不会出现在 DSH 工具输出中。下例适用于 Bash 或 Zsh。

```sh
set -o pipefail
python3 -B -m equity_agent_lab query history 600519 --start 2026-10-01 --end 2026-12-15 \
  --adjustment forward --format series | python3 -B -m equity_agent_lab summarize
```

省略 `--format series` 可获取包含逐日日线和完整元数据的 JSON，建议仅在程序内部消费。只有管道末端的 `summarize --save` 支持保存摘要。默认 JSON 包含 `kind`、`symbol`、`market`、`currency`、`timezone`、`fetched_at`、`source`、`warnings` 和 `data`。命令出错时将原因写到标准错误并以非零状态退出。Python 使用相同的检查，失败时抛出 `DataError`。

```python
from equity_agent_lab.market import get_announcements, get_financials, get_history, get_quote

snapshot = get_quote("600519.SH")
history = get_history("sz000001", "2026-12-01", "2026-12-15", adjustment="backward")
report = get_financials("600519", "2025-12-31", as_of="2026-12-15")
filings = get_announcements("000001.SZ", "2026-03-01", "2026-04-30", keyword="年度报告")
```

### 怎样判断数据可用

- **交易时间**。沪深共用[深交所交易日历](https://www.szse.cn/market/index.html)按月核对开市日。日历不全时停止。快照按[沪市](https://one.sse.com.cn/onething/gptz/)与[深市](https://www.szse.cn/www/English/services/trading/tradOverview/)常规竞价时段判断，`post_close` 表示当日竞价结束，未单独建模盘后固定价格交易。盘前和休市用上一交易日收盘作参照，午休用 11:30 作参照。集合竞价期间若缺少有效开盘价或成交信息，可能无法返回报价。
- **快照时效**。`data.quote_time` 是供应商时间，`fetched_at` 是程序查询时间，`age_seconds` 是时间差。盘中接受最近 60 秒的时间戳，最多容忍 5 秒时钟超前。休市或交易间歇要求时间戳不早于对应时段结束。仅一源通过时给出警告，两源均过期或昨收冲突时失败。同一时点或时段结束后报价不一致时停止。盘中异步价格差异超过 1% 时停止，其余差异保留警告。这些是项目校验规则，不能证明交易所到客户端的实际延迟。
- **日线与复权**。默认 `none`，可选 `forward` 或 `backward`。交易日当天 15:30 前拒绝将当日日线当作完整数据。前复权历史值可能随分红变化。检查 `adjustment_evidence` 和警告，东财通常只提供请求端的复权参数。错码、重复、异常价量或错误币种会导致失败。缺行列入 `missing_dates`，不推断停牌原因，遇到缺口或不足两行时禁止输出计算序列。
- **披露与修订**。`--period` 取自然季末，`--as-of` 默认上海本地今天。披露日或数据更新日晚于截止日时拒绝返回。当前接口无法重建更正前版本或精确到日内的可见时间。研究历史信号时须核实当时的原件。公告按标题关键词筛选，最多 10 页、每页 30 条，`truncated=true` 时缩短时间窗口重查。空列表不能证明未披露。

## 整体架构

### 工作台与 Agent 如何协作

**Web 工作台是主入口**。本地 FastAPI 服务可在前台运行，也可通过 macOS 的 launchd 在后台运行。后端按会话和任务绑定模型，汇总每轮用量。研究对话通过 DSH 调用只读工具，业务页面直接使用同一套 Python 计算引擎。桌面端可按需接手会话。

[![Equity Agent Lab 最新架构图](docs/architecture.png)](docs/architecture.svg)

[架构数据 JSON](docs/architecture.json) · [矢量图 SVG](docs/architecture.svg) · [高清 PNG](docs/architecture.png) · [自主研究的使用方法与数据范围](#让聊天自主研究股票)

**维护架构图时只改 [JSON 源数据](docs/architecture.json)**。`layers` 包含各层、模块、卡片文字和布局，`edges` 通过 `from` 和 `to` 引用模块 ID。直线指定 `x` 或 `y`，折线的 `via` 依次指定起点纵坐标、转折横坐标和终点纵坐标。`label` 控制连线文字的位置。数据文件只记录项目结构，不保存用户设置或研究数据。

在仓库根目录使用 Python 3.9+ 和本机 Chrome 运行[绘图脚本](scripts/render_architecture.py)。默认使用 macOS 的 Google Chrome，可用 `CHROME` 指定浏览器可执行文件。脚本使用临时浏览器配置，不需要启动工作台。

```sh
python3 -B scripts/render_architecture.py
python3 -B scripts/render_architecture.py --check
```

第一条命令生成 SVG 和 PNG，直接修改这两份文件会在下次生成时被覆盖。第二条命令只检查与本机重新生成的文件是否一致，字体或 Chrome 版本差异也可能影响 PNG。变更架构时请同步本节说明，预览后将 JSON、SVG 和 PNG 一起纳入版本管理。

**一条完整的使用路径**是在策略管理页组合规则、创建版本，在历史验证页选择版本、区间和基准并勾选保存。单股、组合、前向模拟与聊天回测共用规则解析、信号、风控及撮合逻辑。结果页的「讨论此结果」把该编号和经过筛选的实验摘要带入会话，工作台展示工具进度和待确认操作。用户从聊天或策略关联成果打开同一实验，无需重新选股或重跑。

| 边界 | 设计与验收要求 |
| --- | --- |
| 工作台聊天 | React + TypeScript 提供会话列表、新建与续聊、流式输出、工具进度、审批、停止和断线恢复。从策略、股票、回测、实验室、报告、投资论点、产业链或事件简报进入聊天时显式关联研究对象。实验讨论使用已完成的结果摘要。论点、产业链和简报会话只解析选定版本，不随来源更新 |
| DSH 运行时 | 由本地后端独立管理，优先验证 [DSH SDK 预设](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/sdk-preset/README.zh.md)和 [JSON-RPC 会话接口](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/sdk/server/README.zh.md)。浏览器只连接应用 API。模型路由和凭据在服务端配置，按 [SDK 配置规则](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/bundle/sdk-app/README.zh.md)单独确认，不假设自动继承 Desktop 的 GPT 设置 |
| 桌面端兼容 | 两端复用仓库中的 Agent 定义、Skill 和工具。通过桌面端控制接口调用工作台后端，按会话 ID 查看状态、发消息、接手或停止同一个 Agent。由后端串行处理同一会话的写操作，另一端可观察进度。接手、重复提交和断线重试都要验证不会重复执行 |
| 业务服务 | FastAPI 和 MCP 复用同一套 Python 服务。策略、验证、模拟账户、追踪、定时任务、报告、论点和产业链各有稳定 ID。投资论点和产业链经用户确认后追加版本。产业链支持从公司反查上下游路径。事件日历按论点版本去重和生成简报，论点与事件都能按日期回看。聊天 Agent 只能通过受限工具查询与计算。SQLite 保存业务状态和索引，沿用现有研究结果文件 |
| 定时任务 | 定量任务直接运行 M5，智能分析由后端提交给 DSH。每个任务只有一个调度来源，按任务与计划执行时点去重。关闭浏览器和 Desktop 后，已启用的任务仍由本机调度与后台服务运行。若运行时不可用，显示原因和重试入口 |
| Agent 维护 | 项目内维护 Skill、预设和插件源码，两端加载同一版本。优先使用 Preset 和 Hook 扩展工作流。只有在默认循环无法满足要求时才替换 Loop，并在隔离的配置中验证和回滚 |

### MCP 工具如何工作

[MCP（Model Context Protocol，模型上下文协议）](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)规定了应用怎样发现和调用工具。一个工具是一项有名称、用途和参数格式的操作。以“分析贵州茅台”为例，Skill 提供研究步骤和核验标准，模型选择要调用的工具，Python 服务负责实际取数和计算。

1. **发现工具**。[DSH 预设](equity_agent_lab/workbench/preset.py)启动本地 Python 子进程 `equity_agent_lab.workbench.mcp`。DSH 通过[标准输入输出](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports#stdio)交换 JSON-RPC 消息，初始化后用 `tools/list` 获取工具名、描述和参数格式。
2. **选择并校验**。模型可先用 `stock_lookup` 核实简称和代码，再请求 `stock_research`。DSH 的[权限 Hook](integrations/dsh/research-policy.mjs)核对实际工具清单、名称和参数。[MCP 服务](equity_agent_lab/workbench/mcp.py)处理 `tools/call`，再次校验参数并选择预定义的本机接口。
3. **取数和计算**。例如 `stock_research` 收到 `{"symbol":"600519.SH","scope":"overview"}` 后，会调用 `POST /api/research/stock`。[研究服务](equity_agent_lab/workbench/stock_research.py)校验证券和日期，按需调用公开数据源及计算引擎，返回指标、时间、来源和缺口。工作台展示调用状态，模型根据结果组织回答。

| 研究工具 | 工作台接口 | 用途 |
| --- | --- | --- |
| `stock_lookup` | `POST /api/research/lookup` | 查询证券简称与代码 |
| `stock_research` | `POST /api/research/stock` | 个股综合研究或单项取数 |
| `stock_backtest` | `POST /api/research/backtest` | 使用真实日线和已有策略版本回测 |
| `strategies` | `GET /api/strategies` | 查询策略规则和版本编号 |
| `records` | `GET /api/records` | 列出本地研究成果 |
| `sample` | `POST /api/validation/sample` | 预览合成单股或组合实验 |
| `replay` | `POST /api/replay` | 复算合成样本的样本外结果 |

研究预设只开放上表七项 MCP 工具，另有 DSH 自带的 `skill` 工具加载研究说明。模型不能自选网址、执行 Shell、写入研究成果或下单。桌面控制工具使用独立清单和授权。可运行 `.venv/bin/python -B -m unittest discover -s tests -p test_research_mcp.py -v`，在隔离端口验证 MCP 进程、HTTP 接口和回测结果，无需模型或公网。

### 已有模块

| 项目位置 | 当前职责 |
| --- | --- |
| [AGENTS.md](AGENTS.md) | 研究边界、证据要求与开发约定 |
| [工作台服务](equity_agent_lab/workbench/) | HTTP、SQLite、任务调度、MCP 控制、审批与 DSH 进程 |
| [模型管理](equity_agent_lab/workbench/models.py) 与 [后台服务](equity_agent_lab/workbench/service.py) | 本地模型目录、角色默认值、用量与健康检查，macOS 后台服务和登录自启 |
| [工作台页面](frontend/src/) | React 与 TypeScript，图表采用交互式 SVG |
| [投资论点](equity_agent_lab/workbench/theses.py) 与 [研究记忆页面](frontend/src/Theses.tsx) | 从指定来源提炼草稿，核对正反证据和复核计划，保存版本并按上海日期回看 |
| [产业链研究](equity_agent_lab/workbench/chains.py) 与 [关系及路径页面](frontend/src/Chains.tsx) | 保存带证据的有向关系，按公司双向查找影响路径，关联固定论点版本 |
| [事件跟踪](equity_agent_lab/workbench/events.py) 与 [事件日历](frontend/src/Events.tsx) | 按论点版本核对催化剂、记录正反证据、提示到期并生成可追溯的增量简报 |
| [策略实验室](frontend/src/Lab.tsx)、[实验服务](equity_agent_lab/workbench/lab.py)与[对照计算](equity_agent_lab/research/lab.py) | FastAPI 管理预检、锁定、授权执行和结果回看。Python 复用组合验证，在同一份样本外数据上对照滑点和市场阶段 |
| [DSH 研究策略](integrations/dsh/) | 工具权限与实际注册清单检查 |
| [策略研究](.agents/skills/strategy-research/SKILL.md) | 把想法转成可检验的规则，定义基准、成本和样本外验证 |
| [股票分析](.agents/skills/stock-analysis/SKILL.md) | 综合财报、行业与事件，寻找反证和下次验证点 |
| [脚本](scripts/link_investing.py) | 在当前仓库接入已有的个人 Skill |
| [命令行](equity_agent_lab/__main__.py) | 供 DSH 和开发者调用同一条计算命令 |
| [统一数据查询](equity_agent_lab/market/) | 在内存中查询行情和披露信息，检查证券、市场时点、交易日与来源冲突 |
| [序列输入](equity_agent_lab/providers.py) | 读取标准输入、校验数据、计算指纹 |
| [计算引擎](equity_agent_lab/engines.py) | 计算区间涨跌幅与历史峰值至后续低点的最大回撤 |
| [策略与回测](equity_agent_lab/backtest/) | 策略校验、收盘信号、次日撮合、现金持仓及回撤核算 |
| [多股票研究](equity_agent_lab/research/) | 历史名单校验、因子筛选、组合与基准比较、样本外验证 |
| [联合研究](equity_agent_lab/analysis/) | 验证候选名单，比较同期财报与同业，定位事件，按适用性计算估值情景和列出冲突 |
| [周期任务与历史记录](equity_agent_lab/periodic/) | 任务校验、单次执行、用户级调度、历史回看与同类结果比较 |
| [结果保存](equity_agent_lab/storage.py) | 按需保存价格摘要或策略实验结果，拒绝覆盖冲突文件 |
| [测试](tests/) | 离线验证数值、异常输入、保存边界与本地 Skill 接入 |

### 一次研究怎样开展

以“低估值、高股息策略过去是否有效，当前有哪些公司值得继续研究”为例。两条流程按同一套时间口径协作。

1. **策略研究**先固定历史股票池、估值与股息口径、基准和拒绝条件，并将样本外区间留到最后。
2. **数据访问**按指定的历史成分名单拉取当时可获得的行情与分红标记。财务数据按披露与更新日期校验，防止将后来的更正稿用于过去的决策。
3. **计算引擎**独立执行选股、成交模拟和风险计算，返回基准对比、费用、回撤与未成交原因。缺少历史成分或关键披露时标记验证范围。
4. **股票分析**接收候选标的、筛选日期和入选依据，复核盈利质量及分红可持续性。今天看到的新证据只更新当前判断。

## 数据与结果边界

| 内容 | 处理方式 |
| --- | --- |
| 实时快照、历史 K 线、原始财务表、公告和新闻全文 | 按需请求，优先内存或管道，任务结束即释放。无需维护全量行情库或定时同步原始数据 |
| 临时文件 | 项目统一使用根目录下的 `tmp/`，按任务创建唯一子目录。脚本、调试日志、预览和测试工作区都放在这里。只清理本次任务生成的内容 |
| 研究记录 | 按需保存策略定义和版本、参数、样本窗口、来源定位、披露时点、输入指纹、结果、最终报告及人工确认的论点、产业链版本、事件摘要和简报引用。反查路径按需计算 |
| 模型凭据、用户会话、个人 Skill | 与版本库分离，由本机管理。DSH 管理会话，工作台按需记录会话与业务对象的关联。避免将整批原始数据或凭据送入对话和日志 |

`tmp/` 已由 [Git 忽略规则](.gitignore) 排除，新克隆在首次使用时创建。项目命令从仓库根目录运行，可用 `mkdir -p tmp && mktemp -d "$PWD/tmp/research-XXXXXX"` 创建本次任务的工作区。需要保留的结果使用 `results/`，个人配置使用 `data/`。临时目录不作为行情缓存。

当前 `summarize` 接收一条序列。输入需提供 `symbol`、`source`（简短来源标识）、`currency`、`adjustment`（`none` 不复权、`forward` 前复权、`backward` 后复权）和 `closes`。每行包含 ISO 日期与正数价格，至少两行，日期严格递增。上游需确认交易日完整、币种和复权口径一致。程序按实际输入计算，不会补造缺失交易日。

摘要保留标的、来源、币种、复权方式、首尾日期、样本数、两项指标、算法版本和规范化输入的 SHA-256。指标以百分数表示，回撤为非负幅度。**输入指纹可以发现数据变化，无法恢复原始数据**。供应商修订历史时，重新取数可能得到不同结果，应保留原实验并标注差异。

## 开发计划

M0–M5 提供可复算的研究能力。M6 起先打通内置聊天和共享业务服务，再逐步增加业务页面。桌面端兼容从接入 DSH 时就要验证。项目不包含实盘下单。

| 阶段 | 交付范围 | 验收条件 |
| --- | --- | --- |
| M0 · 已完成 | DSH 项目 Skill、个人扩展接入、离线计算与可选摘要保存 | 可发现两个项目 Skill，示例涨幅 10%、回撤 25%，默认不写文件，保存结果不含原始序列 |
| M1 · 已完成 | 沪深 A 股快照、日线、财务摘要与公告定位，提供 CLI 和 Python 两种入口 | 能区分休市与过期快照，缺行、重复、错币种、源间冲突有明确处理。请求失败后不残留原始响应 |
| M2 · 已完成 | 单标的版本化策略，分离收盘信号与开盘成交，处理费用、滑点、停牌、涨跌停和 T+1 | 用可手算样本逐笔核对持仓与现金。收盘信号不得当日成交，未来数据变化不改变过去的信号 |
| M3 · 已完成 | 指定历史股票池、9 个因子、4 个指数基准、组合风险指标、样本内策略比较和样本外检验 | 相同输入复算一致，核对成员数、退市、披露与数据修订，改变样本外行情不影响名单和训练结果 |
| M4 · 已完成 | 候选名单交接、同期财务比较、指定同业、公告事件、DCF 与 DDM 情景 | 判断可追溯至带日期的证据，列出反证、未决冲突和失效条件，后续收益不参与公司判断 |
| M5 · 已完成 | 单次任务与 macOS 日历调度共用入口，支持按研究记录回看和比较 | 重复执行不重复写入，失败可定位，保存范围与手工执行一致，调度由用户显式启用 |
| M6 · 已完成 | 共享业务服务、SQLite、FastAPI、MCP，验证独立 DSH 运行时和双端控制 | 关闭 Desktop 后，工作台最小聊天页面仍能发消息、接收流式回复、审批工具和停止任务。桌面端可通过控制接口操作同一 Agent，不重复执行 |
| M7 · 已完成 | 工作台框架、完整 AI 聊天、首页仪表盘、策略管理 | 能恢复会话、从页面带入上下文、创建策略版本，从聊天和策略页打开同一份结果 |
| M8 · 已完成 | 策略验证与历史收益 | 复用 M2、M3，展示交易明细、组合净值、基准和样本外表现。只留存所需的衍生结果 |
| M9 · 已完成 | 前向模拟与策略收益 | 从启用日逐日更新模拟持仓、成交和收益，与历史回测分开展示，重复执行不重复记账 |
| M10 · 已完成 | 股票追踪 | 维护自选股、关注理由、指标、事件时间线和假设失效条件，可从个股页发起研究 |
| M11 · 已完成 | 研究报告中心 | Agent 输出可按授权归档、追溯证据和比较版本，支持从报告继续对话 |
| M12 · 已完成 | 可视化定时任务与执行记录 | 从工作台配置选股与后续分析，显式启停、查看失败和重试，验证不依赖桌面端在线 |
| M13 · 已完成 | DSH 专用预设、Hook 与桌面端扩展 | 两端复用研究规则，验证权限、接手、取消和插件回滚。自定义 Loop 按需评估 |
| M14 · 已完成 | 工作台独立加载六项 investing 扩展，自动查询沪深 A 股，展示证据状态并复用 M2 回测 | [设计、测试和实股验证](docs/acceptance.md#m14--自主股票研究) |
| M15 · 已完成 | [模型与服务管理](#模型与服务) | 聊天可切换模型，管理多个提供方，为研究角色和定时任务选择默认模型。区分本地后端、DSH、模型、行情源与调度器的状态，支持后台启停、重启和登录自启。每轮记录模型、耗时、Token 与费用，标明估算和缺失值。[设计与验收](docs/acceptance.md#m15--模型与服务管理) |
| M16 · 已完成 | [投资论点与研究记忆](#投资论点与研究记忆) | 从追踪或报告提炼假设，人工确认支持与反对证据、失效条件和复核日期。保留版本，能按当时可见信息回看判断。[设计与验收](docs/acceptance.md#m16--投资论点与研究记忆) |
| M17 · 已完成 | [产业链研究](#产业链研究) | 关联上下游、公司、关键环节与研究论点。关系标注来源、日期和不确定性，可从公司反查影响路径。[设计与验收](docs/acceptance.md#m17--产业链研究) |
| M18 · 已完成 | [催化剂与事件跟踪](#催化剂与事件跟踪) | 事件日历按论点展示新证据、反证和到期事项。重复信息去重，无新增条目时不生成重复简报。[设计与验收](docs/acceptance.md#m18--催化剂与事件跟踪) |
| M19 · 已完成 | [策略组件化](#策略组件化) | 组合市场环境、股票池、因子、入场、退出、仓位、风控和成交规则。已知冲突会被拒绝，旧版本仍可复算。[设计与验收](docs/acceptance.md#m19--策略组件化) |
| M20 · 已完成 | [策略实验室](#策略实验室) | 回测前检查数据粒度、可得时点和成交可行性。锁定参数和样本外区间，比较基准、成本敏感性与不同市场阶段的表现。[设计与验收](docs/acceptance.md#m20--策略实验室) |
| M21 · 计划中 | 研究候选池与策略观察池 | 分开记录研究价值与策略触发条件。入池、移出、失效可追溯，按历史时点还原名单并关联回测与前向模拟 |
| M22 · 计划中 | 多 Agent 投研评审 | 多头、空头、行业和财务独立提出证据，风险评审列出冲突、重复来源和未决问题，交由用户确认 |
| M23 · 计划中 | 投资判断复盘 | 到期对照原假设、基准与结果，分开评估判断、执行偏差和成交限制，保留失败案例与未成交原因 |
| M24 · 计划中 | AI 投研首页 | 汇总重要变化、待复核论点、风险与实验结果。可追溯到原始判断、证据和实验版本，区分历史验证与前向模拟 |
