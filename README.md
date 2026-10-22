# Economist Vocab

Mac 上的 Zotero 选词插件与个人本地词库。选中表达，理解它在当前原句中的用法，确认值得学后再收藏。

## 安装与第一次使用

需要 macOS、Python 3.11+ 和 Zotero 10.0.x。源码、期刊、词库数据分别保存，期刊不需要上传 GitHub。

```sh
python3 scripts/install.py
```

1. 在 Zotero 的「工具 → 插件」中，从文件安装 `dist/economist-vocab-0.4.2.xpi`。
2. 打开 <http://127.0.0.1:17863>，在「服务设置」填写自己的 API 密钥。默认 DeepSeek，支持自定义兼容接口。密钥保存到 macOS 钥匙串，不写配置文件。
3. 在「阅读期刊」点击「导入期刊」。插件会在 Zotero 打开时接收固定 PDF 副本，通常 10 秒内完成。无需 Zotero 云账号。
4. 在 Zotero 的内置 PDF 阅读器打开该期刊，选中单词或短语。讲解自动出现，点「展开」看完整卡片，点「加入词库」才生成高亮并保存。
5. 网页查看词条，点击「阅读版 p.N」回到高亮；若高亮被删除，可用「仅跳到该页」。Zotero 的 PDF 打开方式应使用内置阅读器。

完整操作教程见 [使用教程](docs/usage.md)。

## 重复选词与讲解缓存（v0.4.2）

同一个表达、同一句真实原文再次选中时，直接显示上次讲解，并标注「已复用本机讲解」。选区坐标或无意义空白变化不会重复调用 AI；换原句或换表达才单独生成。未收藏的成功讲解也会保存在本机，重启后仍可复用，并进入现有备份。

更换密钥或模型不会自动重做已有讲解，缓存保留最初生成时的服务与模型信息。升级会从旧记录补建缓存，不修改已收藏词卡。复用只影响讲解内容；收藏始终使用本次选区的来源、页码和坐标。当前不提供强制重新生成按钮。

## 数据与原文

- 期刊发现入口为现有资料目录的 `.economist/state.json`，只读，不修改交付记录。默认目录为 `~/Library/Mobile Documents/com~apple~CloudDocs/economist`。
- 只接受已完成且 PDF、EPUB 哈希一致的期刊。只有 PDF 的期刊会提示暂不支持。
- 当前文本与 PDF 坐标一致后，再匹配 EPUB 真实句子。存在歧义时由用户确认；不会让模型补造原文。
- 释义、例句、迷你讲解明确标注 AI 来源，可编辑。只发送表达和选定原句，不上传整本期刊。
- 第一次遇到一个用法建立卡片；再次遇到可补充原句或另建用法。每 50 个新用法一批，补充原句不占新名额。归档不改变原批次。
- 词典按钮打开 Cambridge 搜索。本地 MDX/MDD、StarDict 等词典导入留待实际资源验证后添加，不会抓取词典网站正文。

## 本地运行与停用

服务及数据库在 `~/Library/Application Support/EconomistVocab`；源码不放数据库和密钥。服务只监听 `127.0.0.1:17863`，API 使用随机本机令牌并拒绝跨站访问。插件直接读取本机令牌，不需要手动配对。

```sh
python3 scripts/manage.py status
python3 scripts/manage.py stop
python3 scripts/manage.py start
python3 scripts/manage.py uninstall
```

卸载工具只停用服务和移除登录启动项，不删除学习数据。插件请在 Zotero 插件管理器中卸载。

## 备份与恢复

有变更时更新当天的 SQLite 一致性快照，每半小时检查一次。收藏、编辑和期刊导入也会触发检查。备份位于期刊目录下的 `vocab-backups/`，包含数据库及 `sources/` 固定来源快照，不包含密钥、令牌、日志或虚拟环境。网页可以手动触发备份。

恢复时使用自己可信的备份，保留备份旁的 `sources/` 文件夹，并先停止服务：

```sh
python3 scripts/manage.py stop
"$HOME/Library/Application Support/EconomistVocab/venv/bin/python" -m economist_vocab restore --backup "/完整路径/vocab-backups/vocab-YYYY-MM-DD.sqlite3"
python3 scripts/manage.py start
```

恢复会检查数据库及来源哈希，并保留恢复前数据库的副本。Zotero 附件库仍需保留；如果重建了 Zotero 库，需要重新关联附件，旧批注链接不能自动迁移到另一套 Zotero 库。

## 开发与版本管理

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.lock
.venv/bin/python -m pytest -q
node --test tests/addon.test.cjs
.venv/bin/python scripts/package_addon.py
```

`main` 保持通过检查；短分支、小提交、阶段验收后打标签。GitHub Actions 只使用合成资料，不需要 API 密钥，不上传期刊。运行时依赖锁定在 `requirements.lock`，测试依赖在 `requirements-dev.lock`。

## 实现说明

本机接口包括期刊发现/导入、附件绑定、坐标语境匹配、AI 分析、收藏准备/完成、词条查询编辑和备份。收藏先建立待完成记录，再由插件写入指定批注键，最后确认完成；相同位置重试复用原操作和批注键。

插件以 Zotero 10.0.x 的 `renderTextSelectionPopup`、`renderToolbar` 事件和 `Zotero.Annotations.saveFromJSON` 接入。来源通过附件键和文件哈希识别，不依赖数字 itemID；回跳使用 `zotero://open-pdf`。无公网服务，无自动上传。私有 GitHub 仓库的插件升级采用手动重新打包安装。

尚未实现：多人账号、公开分享、跨设备同步、OCR、间隔复习、本地词典资源导入。
