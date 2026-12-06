# HTTP 接口

| 方法 | 路径 | 响应 |
| --- | --- | --- |
| GET | /health | 数据库就绪状态与 WAL 模式 |
| GET | /v1/actions | 可执行的业务动作名 |
| POST | /v1/actions/{action} | 执行 JSON 对象并返回 result 及 replayed |
| GET | /v1/audit?limit=25 | 最近已提交动作，limit 可取 1–100 |

POST 请求使用 application/json 和固定 Content-Length，最多 256 KiB。错误返回
`{"error":{"code":"…","message":"…"}}`。400 表示请求格式错误，404 表示路由或动作
不存在，409 表示状态冲突，422 表示业务参数非法，503 表示暂时不可用。

只有明确声明可重放的动作才使用 Idempotency-Key。业务读取始终重新读取状态或权限。
审计接口只返回动作、时间和输入摘要。

## 问路单配对动作

东西岗问路单配对的规则与并单语义见 [SLIP_PAIRING.md](SLIP_PAIRING.md)。

| 动作 | 关键字段 |
| --- | --- |
| `register-inquiry-slip` | `slip`、`post`(`east`/`west`)、`at`、`landmarks` |
| `correct-inquiry-landmarks` | `slip`、`revision`（下一版本号）、`at`、`landmarks` |
| `recommend-slip-pairs` | 可选 `at`；返回最优目标值与所有最优配法共有的推荐对 |
| `read-slip-pairing` | `at`；响应区分 `recommended` 与 `merged` |
| `merge-slip-pair` | `merge`、`east_slip`、`west_slip`、`at` |
| `inquiry-slip-history` | `slip`、可选 `limit` |

登记、更正、并单属于可重放写动作，可携带 Idempotency-Key；推荐与回读始终基于当前（或指定
事件时间的）状态重算，不使用回执缓存。
