# 架构与原理

## 1. 核心边界

微信收紧的是公众号后台跨账号文章发现接口，例如 `appmsgpublish` 和 `appmsg list_ex`。公开文章正文页并没有随这些私有列表接口一起消失。

因此项目解决的核心问题是：**旧的文章发现通道失效后，如何继续获取第三方公众号发布的新文章正文。**

恢复链路是：

```text
第三方公众号发布文章
-> 发现文章元数据
-> 获取公开正文
-> SQLite / JSONL
-> 任意下游消费者
```

内容采集层不包含日报、选稿、大模型和投递。这些能力可以消费采集结果，但不能成为“取到内容”的前置条件。

读取微信桌面客户端收到的文章卡片只是发现通道。卡片提供公开文章 URL，正文仍然从 `mp.weixin.qq.com` 公开页获取。以后替换发现通道时，只要仍然产出相同的文章元数据，后面的正文抓取、入库和导出层就不需要改变。

## 2. 为什么当前用本地消息卡片发现内容

文章卡片是微信客户端已经收到的正常消息，包含采集所需的最小元数据：

- 标题；
- 公开文章链接；
- 发布时间；
- 公众号名；
- 摘要；
- 封面；
- 微信消息时间和服务端 ID。

这条路径不需要重新发现 fakeid，也不需要请求公众号后台文章列表。它只处理微信客户端实际收到的新文章卡片。

## 3. 数据流

```text
third-party public account publishes an article
                         |
                         v
             WeChat desktop message card
                         |
              biz_message_*.db (WCDB)
                         |
                 optional mirroring
                         v
                read-only SQLite scan
                         |
                  Zstandard + XML
                         v
                    cards.jsonl
                         |
                 deterministic upsert
                         v
                     cards.db
                         |
              public article body fetch
                         v
              content stored in cards.db
                         |
              +----------+----------+
              |                     |
              v                     v
       articles.jsonl       optional digest layer
              |                     |
              v                     v
      any downstream app     Markdown / PDF / webhook
```

## 4. 两种输入模式

### 4.1 已解密消息目录

`paths.message_dir` 指向包含 `biz_message_*.db` 的目录。所有数据库都用 `mode=ro&immutable=1` 打开。

这是首选模式，因为解密和数据库一致性由使用者已有的工具负责。

### 4.2 单库镜像模式

`paths.encrypted_source` 指向一个加密的 `biz_message_0.db`，`paths.key_file` 指向本地 key registry。

程序按页解密到 `work_dir/mirror/biz_message_0.db`，然后用同样的只读提取器处理镜像。它不会覆盖源数据库。

当前测试覆盖的页布局是：

```text
page size: 4096
reserved tail: 80
IV: 16 bytes at the beginning of the reserved tail
AES key: 32 bytes
```

微信版本变化时，格式可能改变。先运行 `doctor` 和单次 `discover`，确认镜像 `PRAGMA integrity_check=ok`，再用于批量采集。

## 5. SQLite 数据模型

```text
feeds
  account_key (PK)
  account_name
  biz (UNIQUE)
  created_at / updated_at

articles
  id (PK, sha256 of public URL)
  account_key (FK)
  title
  url (UNIQUE)
  digest
  publish_time / publish_at
  wechat_message_time / wechat_server_id
  content
  content_status / content_error
  fetched_at / created_at / updated_at

runs
  id (PK)
  report_date
  status / error
  report_path / article_count
  details_json
```

幂等规则：

- 公开 URL 是文章唯一键。
- 重复发现同一 URL 只更新标题、摘要和封面。
- 正文只缓存一份。
- `content_status=success` 的文章不会被重复抓取。
- 错误默认不重试，避免对公开页造成高频请求；修复问题后可显式重试。

## 6. 内容采集

核心命令是：

```bash
wechat-public-account-content collect --config config.toml
```

执行顺序：

1. 读取本地微信消息库并解析新的公众号文章卡片。
2. 将文章元数据幂等写入 SQLite。
3. 按时间窗口和单次上限选出尚未成功抓取正文的记录。
4. 以配置的延迟逐篇访问公开文章页。
5. 将正文或错误原因写回 SQLite。

采集过程不进行关键词选稿，不调用模型，不生成日报，也不发送 Webhook。

## 7. JSONL 导出契约

`export` 将数据库内容写成每行一个 JSON 对象的 JSONL：

```bash
wechat-public-account-content export --config config.toml --since-hours 168
```

默认只导出 `content_status=success` 的记录。`--include-pending` 可导出失败或待抓取记录，便于诊断。

常用字段包括：

```text
id
account_name
biz
title
url
digest
publish_time / publish_at
content
content_status / content_error
fetched_at
```

JSONL 是稳定的解耦点。下游程序不需要读取微信数据库，也不需要理解 WCDB 或 Zstandard。

## 8. 可选日报消费者

日报生成器是仓库里的一个示例消费者，不属于采集核心：

```text
SQLite -> 时间窗口 -> 确定性选稿 -> 正文 -> 一次模型调用 -> Markdown/PDF/Webhook
```

选稿规则、模型和投递都可以单独配置。日报失败不会改变已经采集成功的正文；采集层也不依赖模型 Key 或 Webhook。

## 9. 调度和故障边界

核心采集建议先低频运行，例如每小时或每天一次，再根据实际文章量调整。不要把高实时性当成需求。

故障要分层判断：

| 层 | 判断方式 |
|---|---|
| 没有新卡片 | `cards.db` 没有新增，`biz_message_*.db` mtime 不变 |
| 有新卡片但无正文 | `content_status=pending/error` |
| 正文成功但导出为空 | 导出时间窗口、账号 allowlist、成功状态过滤 |
| 可选日报失败 | `runs.status=failed`，不影响已采集正文 |
| 可选投递失败 | 本地 Markdown 存在，Webhook 调用报错 |

不要用一个 HTTP 200、一个进程退出码或一个未更新的数据库判断整条链路。
