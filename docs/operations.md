# 运维手册

## 1. 配置检查

```bash
wechat-public-account-content doctor --config config.toml
```

输出中每一项都应为 `"ok": true`。数据库第一次运行前不存在是正常的，会在 `discover` 或 `collect` 时创建。

## 2. 首次启用顺序

```text
doctor
-> discover
-> collect --lookback-hours 24 --limit 5
-> stats
-> export --since-hours 24
-> 检查正文和 JSONL
-> 再启用 timer
```

先小批量确认卡片解析、公开页访问和正文质量，再扩大窗口。不要第一次就把历史窗口和并发量拉满。

## 3. 日常检查

```bash
wechat-public-account-content stats --config config.toml
journalctl --user -u wechat-public-account-content.service -n 100 --no-pager
```

重点看：

- `feeds` 和 `articles` 是否增长；
- `content_success` 是否增长；
- 最近文章是否来自多个第三方来源；
- `content_status=error` 是否持续累积；
- 导出文件是否有内容且字段完整。

## 4. 备份

至少备份：

```text
config.toml（注意权限）
data/cards.db
data/articles.jsonl
data/mirror/refresh_state.json
```

如果启用了可选日报，再备份 `data/reports/`。

密钥和 Webhook 不在 SQLite 中，应从各自的 secret manager 备份。恢复前先停止采集定时器：

```bash
systemctl --user stop wechat-public-account-content.timer
systemctl --user stop wechat-public-account-content.service
```

恢复 SQLite 后执行：

```bash
sqlite3 data/cards.db 'PRAGMA integrity_check;'
```

## 5. 故障矩阵

| 现象 | 检查 | 处理 |
|---|---|---|
| 数据库一直不新增 | 客户端是否在线、有没有新文章、消息库 mtime | 等待正常推送，不要高频轮询 |
| 卡片解析数为 0 | `message_dir`、数据库文件、日志中的 `decode warning` | 用一份样本离线检查 XML/Zstandard 格式 |
| 镜像完整性失败 | `doctor`、key、页参数 | 先用独立目录验证，不覆盖生产数据 |
| 正文失败 | `content_error`、公开 URL | 降频、单篇检查、检查正文页 |
| 错误记录不重试 | `content_status=error` | 确认修复后显式运行 `collect --retry-errors` |
| 导出为空 | `--since-hours`、allowlist、成功状态 | 先加 `--include-pending` 或查看 `stats` |
| 日报生成失败 | 可选层的窗口、选稿阈值、LLM | 不影响已采集正文；先用 `preview` 或 `run --extractive` |
| Webhook 失败 | 环境变量、服务日志 | 消息只在正式群发一次，不要在循环里重试几十遍 |

## 6. 定时器

核心采集模板是：

```text
systemd/wechat-public-account-content.service
systemd/wechat-public-account-content.timer
```

安装前把 unit 中的配置路径改成实际路径：

```bash
systemctl --user daemon-reload
systemctl --user enable --now wechat-public-account-content.timer
systemctl --user list-timers --all
```

查看执行结果：

```bash
systemctl --user status wechat-public-account-content.service --no-pager
journalctl --user -u wechat-public-account-content.service --since today --no-pager
```

模板默认每小时运行一次。文章量大、平台限制明显或不需要及时性时，应降低频率。

## 7. 回滚

先关闭 timer，保留数据库、日志和导出文件，不要删除现场。恢复旧二进制或代码版本后，用 `doctor` 和 `stats` 做只读检查，再手工执行一次：

```bash
wechat-public-account-content collect --limit 1
```

不要用 `rm` 清理数据库来“重新开始”；那会把去重证据、正文缓存和失败记录一起丢掉。
