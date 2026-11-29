# 第三方公众号内容采集

持续采集其他运营者发布的微信公众号文章，把标题、账号、发布时间、公开链接和正文保存成本地 SQLite 与 JSONL。

**核心只有内容采集。** 日报、知识库、全文检索、选题分析或其他处理都只是下游消费者，不属于采集前置条件。`collect` 不选稿、不调用大模型、不生成日报、不发送消息。

当前发现路径是读取微信桌面客户端收到的公众号文章卡片。它绕开已经不可稳定使用的公众号后台文章列表接口，但仍属于获取第三方公众号内容的实现通道，不是产品目标本身。

项目不附带任何公众号名单、账号、Cookie、密钥、服务器地址或业务数据。所有内容来源、输入路径和下游配置都由使用者自己决定。

## 核心产出

```text
第三方公众号发布新文章
-> 当前发现通道：微信客户端收到文章卡片
-> 读取本地 biz_message_*.db
-> 解析文章元数据和公开链接
-> 低频抓取 mp.weixin.qq.com 公开正文
-> 幂等写入 SQLite
-> 导出 JSONL 给任意下游程序
```

采集完成后，数据库中的每篇文章包含：

- 公众号名称和稳定账号标识；
- 标题、摘要、发布时间；
- 微信消息时间和公开文章 URL；
- 正文；
- `pending/success/error` 状态和错误原因；
- 首次发现、更新和正文抓取时间。

## 下游可以做什么

- 生成行业日报、周报或专题报告。
- 写入知识库或向量库。
- 做全文检索、关键词监控和竞品观察。
- 用自己的规则做选题、分类、聚类和摘要。
- 只导出指定时间范围内的内容给其他系统。

仓库同时带一套可选的确定性日报生成器，但它是示例消费者。只想获取内容时，不需要配置模型、PDF 或 Webhook。

## 能采集什么

适合：

- 从人工维护的第三方公众号列表中持续发现新文章。
- 保存正文供后续检索、分析或其他程序消费。
- 在 Linux 桌面或长期在线的内部机器上低频运行。
- 需要幂等去重、失败状态和短期可追溯记录的场景。

边界：

- 只发现微信客户端实际收到的新文章卡片；关注一个账号不会自动回填全部历史。
- 不承诺采集任意公众号的全部历史文章。
- 不高频轮询微信，不绕过平台风控。
- 不是微信官方接口，也不是官方数据导出工具。

## 30 秒离线验证

不需要微信、API Key、模型或网络：

```bash
python3.11 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
wechat-public-account-content demo --output ./demo-output
```

会生成：

```text
demo-output/demo.db
demo-output/articles.jsonl
demo-output/YYYY-MM-DD.md   # 可选日报示例
```

`articles.jsonl` 中能看到合成文章的元数据和正文。看到 `status: success`，说明安装和内容采集核心链路正常。

## 完整安装

要求 Python 3.11 或更高版本，并准备一台已经登录微信桌面客户端的 Linux 机器。

```bash
git clone https://github.com/linda0513lilin/wechat-card-digest.git
cd wechat-card-digest
python3.11 -m venv .venv
. .venv/bin/activate
pip install .
```

生成配置：

```bash
wechat-public-account-content init --output config.toml
```

编辑 `config.toml` 的输入目录：

```toml
[paths]
work_dir = "./data"
message_dir = "/absolute/path/to/decrypted/wechat/message"
```

`message_dir` 里应有只读的 `biz_message_*.db` 文件。如果已经有可靠的本地数据库解密流程，优先使用这一模式。

也支持让本项目刷新一个独立的加密库镜像：

```toml
[paths]
message_dir = ""
encrypted_source = "/absolute/path/to/encrypted/message/biz_message_0.db"
key_file = "/absolute/path/to/keys.json"
key_name = "message/biz_message_0.db"
```

`keys.json` 至少需要包含：

```json
{
  "message/biz_message_0.db": {
    "enc_key": "64-character-hex-key"
  }
}
```

不要提交密钥文件。程序不会把密钥内容写入日志，但使用者仍然必须自己保护本地文件权限。

## 第一次采集

1. 在微信客户端里正常接收目标第三方公众号的新文章卡片。
2. 检查配置和依赖：

```bash
wechat-public-account-content doctor --config config.toml
```

3. 采集卡片元数据和公开正文：

```bash
wechat-public-account-content collect --config config.toml --lookback-hours 24 --limit 10
```

第一次建议只抓少量文章，确认内容质量和网络访问正常。

4. 查看数据库统计：

```bash
wechat-public-account-content stats --config config.toml
```

5. 导出内容给其他程序：

```bash
wechat-public-account-content export \
  --config config.toml \
  --output ./data/articles.jsonl \
  --since-hours 24
```

导出的 JSONL 每行是一篇文章，包含 `account_name`、`title`、`publish_at`、`url`、`content` 等字段。默认只导出正文采集成功的记录；需要连同失败记录一起导出时加 `--include-pending`。

## 常用命令

```bash
wechat-public-account-content init --output config.toml
wechat-public-account-content doctor --config config.toml
wechat-public-account-content discover --config config.toml
wechat-public-account-content collect --config config.toml
wechat-public-account-content stats --config config.toml
wechat-public-account-content export --config config.toml
```

- `discover`：只发现第三方公众号文章卡片并写入元数据，不抓正文。
- `collect`：发现新卡片，并低频抓取尚未成功的公开正文；不选稿、不调模型、不发日报。
- `export`：把数据库中的内容导出成 JSONL，供任意下游程序读取。
- `stats`：查看来源数、文章数、正文成功数和最近文章。

`collect` 的默认窗口和单次上限在配置中调整：

```toml
[collect]
lookback_hours = 168
max_articles = 50
retry_errors = false
```

`retry_errors=false` 会跳过已经失败的文章，避免反复请求。确认问题修复后，可临时运行 `collect --retry-errors`。

## 定时采集

核心定时模板是 `systemd/wechat-public-account-content.service` 和 `systemd/wechat-public-account-content.timer`。先修改其中的配置路径，再安装：

```bash
mkdir -p ~/.config/wechat-public-account-content
cp config.toml ~/.config/wechat-public-account-content/config.toml
mkdir -p ~/.config/systemd/user
cp systemd/wechat-public-account-content.service ~/.config/systemd/user/
cp systemd/wechat-public-account-content.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now wechat-public-account-content.timer
```

模板默认每小时采集一次。应根据实际文章量和平台限制降低频率，不要为了追求实时性高密度请求。

## 可选：生成行业日报

只有在内容已经采集成功、并且确实需要日报时，才使用这一层：

```bash
pip install '.[pdf]'
wechat-public-account-content preview --config config.toml
export OPENAI_API_KEY='...'
wechat-public-account-content run --config config.toml --no-deliver
```

日报生成器使用同一份采集结果，确定性选稿后才调用一次 OpenAI-compatible 模型。Webhook 支持 `generic` 和 `dingtalk`，配置在 `[delivery]`；不配置时就只写本地文件。

不要把 Webhook、API Key 或微信数据库密钥写进配置文件并提交到 Git。

## 故障排查

```bash
wechat-public-account-content doctor --config config.toml
wechat-public-account-content stats --config config.toml
journalctl --user -u wechat-public-account-content.service -n 100 --no-pager
```

- `no biz_message_*.db`：检查 `message_dir`，或加密库和 key 的配置。
- 文章数长期不变：确认客户端是否收到目标公众号的新推送；新关注不会自动补全部历史。
- 有元数据但正文失败：错误会写入 SQLite 的 `content_status/content_error`，检查公开正文页是否可访问。
- `content_status=error` 一直不重试：默认保护策略会跳过错误；修复后显式使用 `--retry-errors`。
- 导出为零篇：检查时间窗口、账号 allowlist 和正文成功状态，必要时加 `--include-pending` 查看失败记录。
- 日报报错 `not enough usable articles`：这是可选日报层的问题，不影响已经采集的正文。

## 隐私和安全

仓库没有作者的个人公众号名单、账号、公司域名、服务器 IP、微信 ID、数据库、密钥、Webhook 或生成日报。

实际运行时会接触本地微信数据库和第三方文章内容，请：

- 只处理你有权访问和使用的数据。
- 给 `config.toml`、数据库和导出目录设置严格权限。
- 不把 `data/`、`demo-output/`、日志、导出的正文或密钥提交到 Git。
- 在公开 issue 中附日志前先脱敏标题、账号名、URL 和路径。

## 开发

```bash
python3.11 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev,pdf]'
pytest
ruff check .
```

更多内容见：

- [架构与原理](docs/architecture.md)
- [运维手册](docs/operations.md)
- [隐私与安全边界](docs/privacy.md)
- [安全报告说明](SECURITY.md)

## 许可证

MIT。使用本工具不代表获得微信平台或任何内容方的额外授权；使用者应自行遵守适用法律、平台规则和内容版权要求。
