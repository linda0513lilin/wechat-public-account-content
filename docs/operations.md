# 运维手册

## 1. 配置检查

```bash
wechat-card-digest doctor --config config.toml
```

输出每一项都应有 `"ok": true`。数据库第一次运行前不存在是正常的，会在 `discover` 时创建。

## 2. 首次启用顺序

```text
doctor
-> discover
-> stats
-> preview
-> run --no-deliver
-> 人工检查 Markdown/PDF
-> 配置 Webhook
-> run
-> 再启用 timer
```

不要跳过 `preview` 和 `run --no-deliver`。这两步能区分“日报输入有问题”和“外部投递有问题”。

## 3. 日常检查

```bash
wechat-card-digest stats --config config.toml
journalctl --user -u wechat-card-digest.service -n 100 --no-pager
```

重点看：

- `feeds` 和 `articles` 是否增长；
- `content_success` 是否增长；
- `runs` 是否连续出现 `success`；
- 最近文章是否来自多个来源；
- `content_status=error` 是否持续累积。

## 4. 备份

至少备份：

```text
config.toml（注意权限）
data/cards.db
data/reports/
data/mirror/refresh_state.json
```

密钥和 Webhook 不在本项目的数据库里，应从各自的 secret manager 备份。

恢复前先停止定时器：

```bash
systemctl --user stop wechat-card-digest.timer
systemctl --user stop wechat-card-digest.service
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
| 正文失败 | `content_error`、公开 URL | 降频、单篇重试、检查正文页 |
| 候选不足 | `stats`、窗口、来源数量 | 等待新卡片或调大窗口；不要靠模型硬凑 |
| 模型报错 | key、base_url、model、状态码 | 先用 `preview` 或 `run --extractive` 验证上游 |
| Webhook 失败 | 环境变量、服务日志 | 消息只在正式群发一次，不要在循环里重试几十遍 |

## 6. 定时器

模板在 `systemd/`。安装前把 `%h/.config/wechat-card-digest/config.toml` 换成实际路径。

```bash
systemctl --user daemon-reload
systemctl --user enable --now wechat-card-digest.timer
systemctl --user list-timers --all
```

查看执行结果：

```bash
systemctl --user status wechat-card-digest.service --no-pager
journalctl --user -u wechat-card-digest.service --since today --no-pager
```

## 7. 回滚

先关闭 timer，保留数据库、日志和报告，不要删除现场。恢复旧二进制或代码版本后，用 `doctor` 和 `stats` 做只读检查，再手工执行一次 `run --no-deliver`。

不要用 `rm` 清理数据库来“重新开始”；那会把去重证据和正文缓存一起丢掉。
