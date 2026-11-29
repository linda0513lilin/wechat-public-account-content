# 第三方公众号行业日报

持续采集其他运营者发布的微信公众号内容，经过确定性选稿和正文解析，生成每日 Markdown/PDF 行业日报。

项目的核心是**第三方公众号内容采集与日报生产**。当前采用的发现路径是读取微信桌面客户端收到的公众号文章卡片：它绕开已经不可稳定使用的公众号后台文章列表接口，但仍属于获取第三方公众号内容的实现手段，而不是产品目标本身。

项目是 local-first 的。它不附带任何公众号名单、账号、Cookie、密钥、服务器地址或业务数据。所有内容来源、输入路径、模型和投递地址都由使用者自己配置。

## 它能做什么

```text
目标列表中的第三方公众号发布新文章
-> 当前发现通道：微信客户端收到文章卡片
-> 只读本地 biz_message_*.db
-> 解析标题、公开链接、发布时间、账号名和摘要
-> 幂等写入 SQLite
-> 按时间窗口和确定性规则选稿
-> 低频抓取 mp.weixin.qq.com 公开正文
-> 调用一次 OpenAI-compatible 模型写成日报
-> 输出 Markdown，可选 PDF 和 Webhook 推送
```

适合：

- 每天从人工筛选过的第三方公众号里采集内容，生成 5-10 条行业摘要。
- 做短期可追溯的行业观察，而不是永久全文归档。
- 在 Linux 桌面或长期在线的内部机器上运行。
- 想让选稿规则确定、模型只负责写作的场景。

不适合：

- 采集任意公众号全部历史文章。消息卡片只来自已经收到的新消息，关注后不会自动回填全部历史。
- 高频轮询微信或绕过平台风控。
- 把本工具当作微信官方接口或官方数据导出工具。

## 30 秒离线验证

不需要微信、不需要 API key、不会访问网络：

```bash
python3.11 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev,pdf]'
wechat-card-digest demo --output ./demo-output
```

命令会生成：

```text
demo-output/demo.db
demo-output/YYYY-MM-DD.md
```

看到 `status: success` 和一份带 `## Daily Brief`、`## Sources` 的日报，说明安装和核心链路正常。

## 完整安装

要求 Python 3.11 或更高版本，并准备一台已经登录微信桌面客户端的 Linux 机器。

```bash
git clone https://github.com/linda0513lilin/wechat-card-digest.git
cd wechat-card-digest
python3.11 -m venv .venv
. .venv/bin/activate
pip install .
```

需要 PDF 时：

```bash
pip install '.[pdf]'
```

生成配置：

```bash
wechat-card-digest init --output config.toml
```

然后编辑 `config.toml` 的两条主路径：

```toml
[paths]
work_dir = "./data"
reports_dir = "./data/reports"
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

## 第一次真实运行

1. 在微信客户端里只看不发，正常接收目标公众号的新文章卡片。
2. 检查配置和依赖：

```bash
wechat-card-digest doctor --config config.toml
```

3. 只抽取本地卡片并写库：

```bash
wechat-card-digest discover --config config.toml
```

4. 查看数据库统计：

```bash
wechat-card-digest stats --config config.toml
```

5. 先做一次不调用模型、不发 Webhook 的预览：

```bash
wechat-card-digest preview --config config.toml
```

6. 配置模型环境变量后生成正式日报：

```bash
export OPENAI_API_KEY='...'
wechat-card-digest run --config config.toml --no-deliver
```

7. 确认日报内容后，再配置 Webhook：

```toml
[delivery]
webhook_provider = "dingtalk" # 或 generic
webhook_url_env = "DIGEST_WEBHOOK_URL"
dingtalk_secret_env = "DINGTALK_SECRET"
```

```bash
export DIGEST_WEBHOOK_URL='...'
export DINGTALK_SECRET='...'
wechat-card-digest run --config config.toml
```

不要把 Webhook、API key 或密钥写进配置文件并提交到 Git。

## 常用命令

```bash
wechat-card-digest init --output config.toml
wechat-card-digest doctor --config config.toml
wechat-card-digest discover --config config.toml
wechat-card-digest stats --config config.toml
wechat-card-digest preview --config config.toml
wechat-card-digest run --config config.toml --extractive --no-deliver
wechat-card-digest run --config config.toml
```

- `discover`：通过本地微信消息库发现第三方公众号的新文章，并把元数据幂等写入 SQLite。
- `preview`：走选稿和正文抓取，只用标题、摘要生成确定性预览，不调用模型，不推送。
- `run --extractive`：完整采集但不调用模型，适合检查输入。
- `run`：发现、正文、模型、Markdown、可选 PDF 和投递。

## 选稿规则

默认规则是确定性的，不让模型决定什么重要：

1. 在 `lookback_hours` 时间窗口内取候选。
2. 标题和摘要里的高价值关键词加分。
3. 泛活动、报名、招聘、预告等关键词降权，不直接硬删。
4. 第一轮每个来源最多取 `same_source_limit` 篇，避免单一账号霸榜。
5. 按分数和时间排序，取到 `max_articles`。
6. 少于 `min_articles` 时不生成日报。

关键词和数量都在 `config.toml` 的 `[selection]` 中调整。

## 输出

Markdown 默认写到：

```text
<reports_dir>/YYYY-MM-DD.md
```

PDF 开启后写到同目录的 `YYYY-MM-DD.pdf`。PDF 需要 `reportlab` 和一份支持中文的 TTF/TTC 字体。

Webhook 支持：

- `generic`：POST `{"title": "...", "text": "...Markdown..."}`。
- `dingtalk`：使用钉钉自定义机器人 Markdown 格式，可选加签。
- `none`：只落文件，不推送。

## 定时运行

`systemd/` 目录提供模板。先修改其中的配置路径，再安装：

```bash
mkdir -p ~/.config/wechat-card-digest
cp config.toml ~/.config/wechat-card-digest/config.toml
mkdir -p ~/.config/systemd/user
cp systemd/wechat-card-digest.service ~/.config/systemd/user/
cp systemd/wechat-card-digest.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now wechat-card-digest.timer
```

模型 key 和 Webhook 应放在服务环境文件中，或由用户级 secret manager 注入。不要把明文密钥写进 systemd unit。

## 故障排查

先看这三处：

```bash
wechat-card-digest doctor --config config.toml
wechat-card-digest stats --config config.toml
journalctl --user -u wechat-card-digest.service -n 100 --no-pager
```

- `no biz_message_*.db`：检查 `message_dir`，或加密库和 key 的配置。
- 卡片数长期不变：确认客户端是否收到新推送；新关注不会自动补全部历史。
- 卡片有、正文失败：错误记录会写入 SQLite 的 `content_status/content_error`；检查公开正文页是否可访问。
- `not enough usable articles`：等待更多来源产生新卡片，或调整窗口和阈值。
- 模型失败：检查 OpenAI-compatible 接口、模型名、key 和 `base_url`。
- PDF 失败：检查 `reportlab`、字体路径和字体授权。

## 隐私和安全

仓库没有作者的个人公众号名单、账号、公司域名、服务器 IP、微信 ID、数据库、密钥、Webhook 或生成日报。

实际运行时，本地微信数据库和抓到的正文仍然包含个人信息或版权内容。请：

- 只处理你有权访问和使用的数据。
- 给 `config.toml`、数据库和报告目录设置严格权限。
- 不把 `data/`、`demo-output/`、日志或密钥提交到 Git。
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
