# Economist Vocab · 服务 v0.5.1 / 插件 v0.5.0

Mac 上的 Zotero 阅读助手：支持 Economist 和有文字层的英文论文 PDF，使用本机朗文 LDOCE5 提供候选释义，AI 结合真实原句筛义。论文与 Economist 使用独立词库和批次。

## 安装

需要 macOS、Python 3.11+、Zotero 10.0.x。

```sh
python3 scripts/install.py
```

在 Zotero「工具 → 插件」从文件安装 `dist/economist-vocab-0.5.0.xpi`，升级后重新打开 PDF 标签页。

打开 <http://127.0.0.1:17863>：

1. 「服务设置」保存兼容 API 地址、模型与密钥。密钥进入 macOS 钥匙串。
2. 点击「建立／重建朗文索引」。默认读取期刊资料目录下 `Apple词典分享/LDOCE5.dictionary`，不安装系统词典、不改变系统偏好。首次校验整个正文及别名索引，原包只读；失败时保留旧索引。
3. 「阅读资料」导入 Economist 或选择论文 PDF。论文最大 100 MB；扫描版、不可读加密 PDF 不支持。
4. 或在 Zotero 已有 PDF 阅读器点击「加入论文词库」，直接使用当前附件。
5. 选中单词或短语，先看朗文候选，再由 AI 自动筛义；点击收藏才保存词卡并建立高亮。

## 查词与来源

- 只接入当前 LDOCE5 Apple 词典包的核心文字、词形与短语，不播放音频、执行脚本或展示原版媒体。
- AI 接收选中表达、真实原句与相关朗文候选，返回义项 ID。本机校验 ID，词典原文从本地索引取回；AI 释义、例句及讲解单独标注。
- 缺词或无合适义项时标为「AI 补充，朗文未覆盖」。网络故障仍可查看离线释义并重试；新词卡在讲解成功后收藏。
- 同词同句同词典版本复用结果，跨库共享讲解缓存，收藏记录分别保存。更换密钥或模型不自动重做已有结果。
- 旧词卡与人工修改保留；旧版 AI 缓存第一次进入朗文流程时补做筛义。
- 「查看完整朗文词条」打开本地完整文字，不跳转系统词典。

Economist 仍只导入 `.economist/state.json` 中完成且哈希一致的 PDF＋EPUB。论文直接从 PDF 文本块提取原句，保留列边界；原句不确定时需要手动确认或重选完整句子，不由 AI 编造。

## 两个词库

「我的词库」顶部选择 Economist／论文。搜索、归档、重复用法合并与每 50 个新用法一批分别管理。补充原句不增加新用法名额。来源按哈希固定，支持多个 Zotero 附件绑定，每条出现记录保留自己的附件键、批注键和选区。

点击原文下的页码回 Zotero，高亮失效时用「仅跳到该页」。论文标为 PDF 页码，Economist 使用生成后的阅读版页码。请用普通浏览器确认打开 Zotero；内置浏览器可能限制 `zotero://`。

## 运行与备份

源码在 `~/Developer/economist-vocab`，数据与运行环境在 `~/Library/Application Support/EconomistVocab`。服务只监听 `127.0.0.1:17863`，API 需要本机随机令牌，拒绝跨站请求。

```sh
python3 scripts/manage.py status
python3 scripts/manage.py stop
python3 scripts/manage.py start
python3 scripts/manage.py uninstall
```

卸载只停服务与移除登录启动，不删除学习数据。

收藏、编辑、导入会触发备份，另每半小时检查变更。也可在网页手动备份。`vocab-backups/` 包含学习数据库、已收藏词典证据、期刊及论文来源快照；不包含密钥、令牌、运行环境或可重建的整本朗文索引。

恢复请保留整个备份目录与旁边 `sources/`：

```sh
python3 scripts/manage.py stop
"$HOME/Library/Application Support/EconomistVocab/venv/bin/python" -m economist_vocab restore --backup "/完整路径/vocab-backups/vocab-YYYY-MM-DD.sqlite3"
python3 scripts/manage.py start
```

恢复兼容旧备份，保留恢复前数据库。Zotero 附件与批注库仍需保留。重大升级前另留旧版一致性备份；回退版本时同时恢复对应数据库。

## 开发

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.lock
.venv/bin/python -m pytest -q
node --test tests/addon.test.cjs
python3 scripts/package_addon.py
```

GitHub Actions 仅使用合成 PDF、词典 XML 与二进制索引夹具；不调用付费 AI，不上传论文、词典、生成索引、学习数据或密钥。`main` 验证通过后合并并打版本标签。

尚不包含 OCR、公开分享、跨设备同步、间隔复习和词典音频／原版排版。

## AI 异常与重试

- 「HTTP 503」表示服务商暂时繁忙，不代表密钥失效；500/502/504、限流、网络断开和空讲解等短暂异常会自动尝试，最多 3 次。单轮 AI 等待上限 52 秒，排队最多 8 秒；仍失败时点浮窗「重试讲解」，不必反复刷新或重新保存密钥。
- 「HTTP 401/403」需要检查访问权限或密钥；「HTTP 402」需要检查服务商账户余额；「HTTP 400/404/422」需要检查接口地址、模型及兼容性。这些错误不会盲目重试。
- 断网或服务商繁忙时，朗文候选释义与已缓存讲解仍可查看。错误结果不会进入缓存；已有收藏不受影响。
- 本次修复只升级本机服务至 v0.5.1，继续兼容已安装的 v0.5.0 插件，无需重装插件。服务商持续故障仍需等待恢复，或由你在设置中切换自己的兼容服务。
- 诊断日志位于 `~/Library/Application Support/EconomistVocab/ai-diagnostics.log`，仅记随机请求编号、错误类别、HTTP 状态、尝试次数和耗时，不含密钥、选词、原句或模型返回正文。日志限大小轮换，仅本机用户可读写，不上传 GitHub。
