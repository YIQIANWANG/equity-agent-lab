# 版本发布

里程碑描述研发进度，版本号标识可安装的代码。日常把用户可见的变化写入 [更新日志](../CHANGELOG.md) 的 `[Unreleased]`。同一版可包含多个里程碑。修复可递增补丁号，新增兼容功能可递增次版本号。破坏兼容性时单列迁移与回退说明。

## 开发期间

工作台的前端和 Python 后端一起交付，共用一个产品版本。日常提交只需维护未发布条目，并运行 `python3 -B scripts/release.py check` 检查版本一致性。完成里程碑不会触发发版。正式发布时从本次版本条目生成发布说明，避免手动维护两份内容。

涉及目录变动时，对照[项目目录](../README.md#项目目录)更新升级说明和示例路径，用只含受版本管理文件的副本验证启动。检查 `examples/strategies/` 中的内置示例完整，确保候选文件没有个人参考、业务数据库、凭据、临时目录和备份。

## 准备候选版本

以下以 `0.2.0` 为例。仅支持无前导零的三段数字版本。脚本只处理本地文件，不提交、推送或发布。独立的 DSH 预设包使用自己的插件版本，未改动插件时不用同步提升。

```sh
python3 -B scripts/release.py check
python3 -B scripts/release.py prepare 0.2.0
```

确认范围后，运行以下命令。脚本将 Python、前端及 npm 锁文件的两个根版本同步，把未发布条目移至带日期的版本段，保留下轮入口。

```sh
python3 -B scripts/release.py prepare 0.2.0 --apply
python3 -B scripts/release.py check
python3 -B scripts/release.py notes
git diff -- CHANGELOG.md pyproject.toml frontend/package.json frontend/package-lock.json
```

## 检验和发布

1. 按 [README](../README.md#启动工作台) 在干净目录安装依赖。运行下列回归，在隔离环境验证浏览器、模型权限与升级。涉及数据迁移时先做本地备份与回退演练。联网实股或付费模型验证另行授权。
2. 核对本轮源码、配置样例和日志，检查待发布提交范围。排除凭据、个人配置、运行目录、数据、截图和研究成果，并核对提交及标签邮箱。确认评审通过后再提交、推送候选代码。
3. 在准备发布的提交上重新运行 `check` 和 `notes`，确认未发布栏已清空，输出、工作区、提交和远端分支都正确。以下发布命令以已审核的 `master` 为例。每次只推送一个新标签，不覆盖既有标签。
4. 在 [GitHub Releases](https://github.com/YIQIANWANG/equity-agent-lab/releases) 选择对应标签创建草稿，复制 `notes` 输出，按需补充升级步骤，检查后发布。GitHub 自动提供标签对应的源代码。无需上传个人工作目录。操作见 [GitHub 发布说明](https://docs.github.com/en/repositories/releasing-projects-on-github/managing-releases-in-a-repository)。

本地回归命令如下。

```sh
mkdir -p tmp
export TMPDIR="$PWD/tmp"
.venv/bin/python -B -m unittest discover -s tests -v
(cd frontend && npm ci && npm run build)
sh scripts/test_browser.sh
.venv/bin/python -B scripts/verify_dsh.py
.venv/bin/python -B scripts/verify_desktop.py
git diff --check
git diff --cached --check
```

只有决定对外发布时，才在项目根目录执行这一组命令。脚本从已校验的前端清单读取标签版本，并核对目标分支和远端，末尾的 `push` 会写入 GitHub。

```sh
git fetch origin master &&
  version="$(python3 -B -c 'import json; print(json.load(open("frontend/package.json"))["version"])')" &&
  test "$(git branch --show-current)" = master && test "$(git rev-parse HEAD)" = "$(git rev-parse FETCH_HEAD)" &&
  test -z "$(git status --porcelain)" &&
  python3 -B scripts/release.py check &&
  python3 -B scripts/release.py notes &&
  git tag -a "v$version" -m "Equity Agent Lab $version" &&
  git push origin "refs/tags/v$version"
```

## 回退

停止工作台，保留本机数据备份。目录调整前后的双向核对见[旧版目录迁移](../README.md#旧版目录迁移)。回退到旧版需先在副本恢复其 `results/` 与 `strategies/` 路径，不要覆盖新数据或把个人资料还原进待提交文件。从上一标签重新安装和构建，在副本中验证原库兼容性。若涉及不兼容的存储变更，使用对应版本备份并先核对新增记录。已发布版本出现问题时，保留原标签并发布新的修复版本。
