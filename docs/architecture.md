# 架构与原理

## 1. 产品目标与实现路径

产品目标是持续获取第三方公众号发布的内容，并从中筛选、抓取和生成行业日报：

```text
第三方公众号内容采集 -> 标准化候选库 -> 确定性选稿 -> 正文 -> 日报
```

“从本地微信消息卡片发现文章”是当前的内容采集通道，不是产品核心。换一种可靠的第三方公众号内容发现通道后，后面的入库、选稿、正文和日报层仍然成立。

## 2. 问题拆解

日报系统原来把两件事绑在一起：

```text
公众号后台私有接口 -> 文章列表元数据 -> 正文 -> 日报
```

当列表接口被平台收紧时，整个系统会因为第一个环节为空而停摆。页面能打开、登录态正常、公开正文能读，都不能说明文章列表还能用。

当前的第三方公众号内容发现链路是：

```text
微信客户端消息卡片 -> 本地消息库 -> 本项目 SQLite -> 正文 -> 日报
```

日报生成器只依赖标准化的文章元数据，不关心文章由哪个发现通道进入候选库。

## 3. 数据流

```text
                +-----------------------+
                | WeChat desktop client |
                +-----------+-----------+
                            |
                 new article-card message
                            v
              biz_message_*.db (local WCDB)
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
          window + keyword score + source cap
                            v
                 selected article list
                            |
                 public article fetch
                            v
                  one LLM completion
                            v
             Markdown / PDF / webhook delivery
```

## 4. 为什么当前用本地消息卡片发现内容

文章卡片是客户端已经收到的正常消息。它包含日报发现所需的最小元数据：

- 标题；
- 公开文章链接；
- 发布时间；
- 公众号名；
- 摘要；
- 封面；
- 微信消息时间和服务端 ID。

这条路径不需要重新发现 fakeid，也不需要请求公众号后台文章列表。

边界同样明确：它只发现客户端实际收到的新卡片，不能凭一个关注关系回填任意历史内容。

## 5. 两种输入模式

### 5.1 已解密消息目录

`paths.message_dir` 指向包含 `biz_message_*.db` 的目录。所有数据库都用 `mode=ro&immutable=1` 打开。

这是首选模式，因为解密和数据库一致性由使用者已有的工具负责。

### 5.2 单库镜像模式

`paths.encrypted_source` 指向一个加密的 `biz_message_0.db`，`paths.key_file` 指向本地 key registry。

程序按页解密到 `work_dir/mirror/biz_message_0.db`，然后用同样的只读提取器处理镜像。它不会覆盖源数据库。

当前测试覆盖的页布局是：

```text
page size: 4096
reserved tail: 80
IV: 16 bytes at the beginning of the reserved tail
AES key: 32 bytes
```

微信版本变化时，格式可能改变。先运行 `doctor` 和单次 `discover`，确认镜像 `PRAGMA integrity_check=ok`，不要直接用生产日报去试探。

## 6. SQLite 数据模型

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
  content
  content_status / content_error
  fetched_at
  created_at / updated_at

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
- 每次日报运行写入 `runs`，便于追溯。

## 7. 选稿

模型不参与选稿。选稿过程只使用数据库里的确定性字段：

1. 按 `publish_time` 切候选窗口。
2. 对标题里的高价值关键词加分。
3. 对摘要里的相关性加少量分。
4. 对报名、预告、招聘等标题降权，而不是硬删除。
5. 加时间衰减，避免旧内容长期霸榜。
6. 第一轮按来源限流，防止一个账号占满全部名额。
7. 截到 `max_articles`，少于 `min_articles` 就失败退出。

这样调规则时能解释每一次入选和落选，而不是让模型事后重排。

## 8. 正文抓取

正文抓取只请求公开文章页，使用普通浏览器 User-Agent。解析器优先寻找：

```text
h1#activity-name
#js_content
meta[property=og:title]
var msg_title
var nickname
```

出现环境异常页、正文过短或链接失效时，文章会记录 `content_status=error`，不会把空正文送给模型。

公开页访问仍可能受到网络、区域、频率或平台策略影响。失败时应降频并检查真实页面，而不是脚本自动重试几十次。

## 9. 模型只写作一次

正文抓取完成后，所有入选文章一次性送入一个 OpenAI-compatible chat completion。Prompt 要求：

- 只使用提供的文章；
- 不编造事实、日期、来源或链接；
- 输出固定章节；
- 不重复输出来源链接。

程序在模型输出之后追加本地验证过的来源列表，避免模型生成错误 URL。

同一个日报正文直接写 Markdown，PDF 从同一份 Markdown 渲染，Webhook 也发送同一份内容。不要为不同渠道再次调用模型。

## 10. 调度和故障边界

推荐每天单班运行：先同步本地文章卡片，再生成日报。不要把四班制当作默认值；窗口被切碎后，候选数量和质量都会下降。

互不相同的失败层级：

| 层 | 判断方式 |
|---|---|
| 没有新卡片 | `cards.db` 没有新增，`biz_message_*.db` mtime 不变 |
| 有卡片但无正文 | `content_status=error` |
| 正文成功但日报失败 | `runs.status=failed` |
| 日报成功但投递失败 | 本地 Markdown 存在，Webhook 调用报错 |

这四层不能混在一起用一个 HTTP 200 或一个绿色服务状态判断。
