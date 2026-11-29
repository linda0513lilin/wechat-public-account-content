# 第三方公众号内容获取

**Automatically collect article content from third-party WeChat Official Accounts.**

微信收紧公众号后台的文章列表接口后，`/cgi-bin/appmsgpublish`、`/cgi-bin/appmsg?action=list_ex` 这类跨账号文章发现方式已经不能稳定工作。继续修旧接口，解决不了“今天还能不能拿到第三方公众号文章”的问题。

这个项目解决的就是这一件事：

> 当公众号后台的文章列表接口失效后，继续发现其他公众号发布的新文章，并获取公开正文。

内容采集是核心。日报、知识库、检索、分类和摘要都可以消费采集结果，但都不参与内容获取本身。

## 已失效通道与当前恢复通道

| 通道 | 当前情况 |
|---|---|
| 公众号后台 `appmsgpublish` / `appmsg list_ex` | 跨账号发现被频控或回收，常见 `200013` |
| 用 fakeid 枚举第三方账号文章 | 没有稳定的官方公开接口 |
| 微信客户端收到的第三方公众号文章卡片 | 可以正常携带标题、账号、发布时间和公开文章 URL |
| `mp.weixin.qq.com/s?...` 公开文章页 | 低频单篇访问时可以读取正文 |

因此当前方案不再请求后台文章列表，而是利用仍然存在的事实：

```text
第三方公众号发布新文章
-> 微信桌面客户端收到文章卡片
-> 读取本地 biz_message_*.db
-> 从卡片解析公开文章 URL
-> 低频访问 mp.weixin.qq.com 公开正文页
-> 正文写入 SQLite，并导出 JSONL
```

这条路径不依赖 fakeid，不调用公众号后台文章列表，不做 RPA 点击，也不需要公众号运营后台权限。

## 能拿到什么

每篇正文采集成功后，会保存：

- 第三方公众号名称和稳定账号标识；
- 标题、摘要、发布时间；
- 公开文章 URL；
- 正文；
- 正文抓取状态和错误原因；
- 消息时间、入库时间和抓取时间。

这些数据可以直接导出成 JSONL，交给日报、知识库、搜索引擎或其他程序使用。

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

`articles.jsonl` 每行是一篇文章，包含 `account_name`、`title`、`url`、`content` 和 `content_status`。离线演示能生成两条带正文的记录，说明安装、SQLite 入库和 JSONL 导出正常。

## 安装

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

配置本地消息库：

```toml
[paths]
work_dir = "./data"
message_dir = "/absolute/path/to/decrypted/wechat/message"
```

`message_dir` 中需要只读的 `biz_message_*.db`。也可以让项目刷新独立的加密库镜像：

```toml
[paths]
message_dir = ""
encrypted_source = "/absolute/path/to/encrypted/message/biz_message_0.db"
key_file = "/absolute/path/to/keys.json"
key_name = "message/biz_message_0.db"
```

`keys.json` 至少包含：

```json
{
  "message/biz_message_0.db": {
    "enc_key": "64-character-hex-key"
  }
}
```

## 第一次真实获取

先让微信客户端正常收到目标第三方公众号的新文章，然后检查环境：

```bash
wechat-public-account-content doctor --config config.toml
```

只抓 2-3 篇做验证：

```bash
wechat-public-account-content collect \
  --config config.toml \
  --lookback-hours 24 \
  --limit 3
```

成功标准不是进程退出码，而是文章记录满足：

```text
content_status = success
正文长度 >= 200
页面不是“当前环境异常”
```

查看结果：

```bash
wechat-public-account-content stats --config config.toml
```

导出已经拿到的正文：

```bash
wechat-public-account-content export \
  --config config.toml \
  --output ./data/articles.jsonl \
  --since-hours 24
```

## 常用命令

```bash
wechat-public-account-content discover --config config.toml
wechat-public-account-content collect --config config.toml
wechat-public-account-content stats --config config.toml
wechat-public-account-content export --config config.toml
```

- `discover`：只读取公众号文章卡片并保存元数据，不访问正文页。
- `collect`：发现新卡片并低频抓取公开正文；不选稿、不调模型、不生成日报、不推送。
- `export`：导出 JSONL，供任意下游程序读取。
- `stats`：查看来源数、文章数和正文成功数。

采集范围在 `config.toml` 中控制：

```toml
[collect]
lookback_hours = 168
max_articles = 50
retry_errors = false
```

`retry_errors=false` 会跳过已经失败的文章，避免持续请求公开页。确认页面或网络问题修复后，再运行：

```bash
wechat-public-account-content collect --config config.toml --retry-errors
```

## 定时采集

核心定时模板：

```text
systemd/wechat-public-account-content.service
systemd/wechat-public-account-content.timer
```

安装：

```bash
mkdir -p ~/.config/wechat-public-account-content
cp config.toml ~/.config/wechat-public-account-content/config.toml
mkdir -p ~/.config/systemd/user
cp systemd/wechat-public-account-content.service ~/.config/systemd/user/
cp systemd/wechat-public-account-content.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now wechat-public-account-content.timer
```

模板默认每小时采集一次。文章量少或平台限制明显时应降低频率，避免高密度请求。

## 下游用途

JSONL 是采集层和下游之间的解耦点。可以接：

- 行业日报、周报和专题报告；
- 知识库或向量库；
- 全文检索和关键词监控；
- 分类、聚类、摘要和选题分析。

仓库附带的日报生成器只是一个可选消费者，需要时才运行：

```bash
wechat-public-account-content preview --config config.toml
wechat-public-account-content run --config config.toml --no-deliver
```

不配置模型、PDF 或 Webhook，不影响正文采集和 JSONL 导出。

## 故障判断

```bash
wechat-public-account-content doctor --config config.toml
wechat-public-account-content stats --config config.toml
journalctl --user -u wechat-public-account-content.service -n 100 --no-pager
```

- `no biz_message_*.db`：消息目录或加密库配置错误。
- 没有新文章：微信客户端没有收到目标公众号的新卡片。
- 有卡片但正文失败：查看 `content_error`，检查公开文章 URL 和网络出口。
- 导出为空：检查时间窗口、账号 allowlist 和 `content_status`。
- 日报失败：只影响可选日报层，已经采集的正文仍然存在。

运行时的消息库、正文和导出文件都保存在本机。第三方内容可能受版权和平台规则约束，使用和再发布时自行处理权限与合规。

## 开发

```bash
python3.11 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev,pdf]'
pytest
ruff check .
```

详细架构和运维说明：

- [架构与原理](docs/architecture.md)
- [运维手册](docs/operations.md)
- [隐私与安全边界](docs/privacy.md)

## 许可证

MIT。
