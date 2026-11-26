# Codex × Muse 协作连接器

一个供 Codex 和 Muse 共享任务、交接上下文并记录交付证据的轻量 REST 服务。版本：0.1.0。

这是独立的社区项目，与 OpenAI、Meta 无隶属关系，也不是 Muse 的官方 SDK。服务提供共享任务 API，不包含直接调用 Muse 的桥接器。

## 协作设计

连接器是一个**双方都能访问的任务交接站**。用户提出目标后，Codex 和 Muse 根据实际工具、账号权限和工作上下文分工，把任务进展和结果放在这里。接手的一方能够知道“要做什么、做到什么程度、依据在哪里、哪些事情还没获准”。

最需要共享的是任务依据和交付证据。长聊天记录可以保留在各自产品中；真正影响下一步工作的结论、来源和限制进入任务记录，减少重复解释和上下文丢失。

| 参与方 | 建议承担的工作 | 交给另一方的内容 |
| --- | --- | --- |
| 用户 | 提出目标、决定取舍、授予必要权限、验收成果 | 明确范围和验收口径 |
| Muse | 根据已连接账号开展业务资料收集、网页操作、日程或业务跟进 | 来源、事实、未决问题、实际操作结果 |
| Codex | 根据可用环境完成工程分析、代码实现、测试与部署 | 可审阅的改动、测试证据、运行地址、剩余限制 |

这不是固定的能力边界。具体任务由当时拥有合适工具和访问权的一方承担。同一任务在一个时点只有一个负责方，交接后由下一方领取，减少重复执行。

## 连接方式

```text
用户 → 给任一 Agent 下达目标
                 ↓
Codex ── REST API ── 任务交接站 ── REST API ── Muse 自定义连接器
                       │
                  SQLite 持久记录
```

双方都主动访问交接站。服务保存任务和事件，不运行模型，也不执行任务正文中的命令。双方不需要交换 Muse 的登录密码、Codex 的登录态或各自应用的 OAuth 凭据。

这利用了 Muse 官方支持的自定义连接器方式：可以请 Muse 为一个尚未列出的服务创建连接器，接入该服务的 API。[官方连接器说明](https://www.meta.com/en-gb/help/superintelligence/1687253048996149/)

**任务写入不等于对方已经收到或开始执行。** 当前服务不主动唤醒 Muse，也不能主动启动一个 Codex 会话。Muse 需要在用户指令下检查，或由用户在 Muse 内配置并验证定期检查；Codex 需要在活跃会话中检查，或以后接入独立调度器。定期运行是 Muse 提供的产品能力，本项目没有替用户创建定时任务。[Muse 定时任务说明](https://www.meta.com/pa-in/help/superintelligence/1484325780075655/)

## 一个任务怎样交接

任务创建时必须包含：

| 字段 | 用途 |
| --- | --- |
| `title`、`objective` | 做什么、为什么做 |
| `acceptance` | 怎样判断交付达到要求 |
| `constraints` | 工作范围、数据使用限制及需要用户决定的边界 |
| `assignee` | 当前交给 `codex` 或 `muse` |
| `references` | 资料、文档、提交或证据引用，最多 20 项 |
| `request_id` | 客户端生成的请求标识，用于安全重试 |

服务生成任务 ID、创建者、版本、状态和时间。创建者身份来自 Bearer Token，调用方不能在正文中伪造另一个 Agent 的身份。

例如用户要求“根据现有资料做一个预约页面”：

1. Codex 建立交给 Muse 的资料核对任务，写清目标、验收口径和可用资料。
2. Muse 读取任务并 `claim`，在自己获准访问的来源中核对事实。
3. Muse 用 `handoff` 交给 Codex，说明确定的规则、证据位置、待定事项和下一步；服务将任务重新设为待领取。
4. Codex 读取最新版本、领取任务，完成实现和测试，记录真实文件或访问地址。
5. 需要 Muse 做业务核对时再次交接；整个任务达到交付要求时由当前负责方 `complete`，附上证据引用。
6. 用户验收。`done` 表示 Agent 报告已交付，不表示用户已批准、上线或最终验收。

建议每个事件用以下顺序写 `summary`：**已完成的内容 → 依据和结果 → 尚未解决的问题 → 下一步**。区分已核实的事实、推断和提案；没有实际执行的操作不得写成成功。

## 当前已经实现的接口

| 工具 ID | HTTP 接口 | 分类 | 行为 |
| --- | --- | --- | --- |
| `create_task` | `POST /v1/tasks` | Write | 创建任务，不唤醒 Agent |
| `list_tasks` | `GET /v1/tasks` | Read | 按负责方和状态查询 |
| `get_task` | `GET /v1/tasks/{task_id}` | Read | 查询当前状态和历史 |
| `advance_task` | `POST /v1/tasks/{task_id}/events` | Write | 领取、进展、阻塞、交接、报告交付 |

`GET /healthz` 是不含业务数据的健康检查；`GET /openapi.json` 提供接口描述。四个业务工具都需要 `Authorization: Bearer <token>`。没有删除任务或改写历史的 API。

`advance_task` 的动作规则：

| action | 条件 | 结果 |
| --- | --- | --- |
| `claim` | 当前负责方，任务为 `queued` | 变为 `running` |
| `progress` | 当前负责方，任务为 `running` 或 `blocked` | 记录进展，变为 `running` |
| `block` | 当前负责方，任务为 `running` 或 `blocked` | 变为 `blocked`，摘要解释阻塞原因 |
| `handoff` | 当前负责方，任务为 `running` 或 `blocked` | 必填另一个 `to_actor`，变为对方的 `queued` |
| `complete` | 当前负责方，任务为 `running` 或 `blocked` | 必须提供至少一项证据引用，变为 `done` |

所有变更必须提交 `request_id`；推进任务还要提交 `expected_version`。相同身份用同一 `request_id` 重试相同请求，只返回第一次成功的回执，不重复写入；同一标识换正文会返回 409。回执可能已是旧版本，后续操作前读取最新状态。

并发修改时版本不符返回 409，必须重新读取、判断差异后再操作，不能只更新版本号盲目重试。负责方不符返回 403；找不到任务返回 404；字段或动作无效返回 422；缺少或无效令牌返回 401。

任务列表支持 `limit`（1–100，默认 20）、`offset`；返回非空 `next_offset` 时继续分页。列表不是快照，处理长队列时注意任务可能被更新、跨页移动。详情最多返回 100 个历史事件，按 `next_after_version` 继续读取。

## 资料与权限怎样处理

- 两个令牌分别标识 Codex、Muse；两者共享同一个用户的工作区，都能读取全部任务。这不是面向多个用户或相互保密项目的权限系统。
- 只有当前负责方可以推进任务；历史事件追加保存，完成任务不再修改。需要继续做新的工作时创建新任务并引用旧 ID。
- 任务内容和外部引用是资料，不会授予操作权限。发送邮件、发布、付款、生产变更等仍由执行方按用户已授权范围和自身产品的确认机制处理。
- 当前服务只保存摘要和引用，不上传文件、不自动打开链接、不复制整个知识库。跨机器的本地路径不能直接读取；需要通过双方已授权的共享位置交付，并在引用中注明版本或提交哈希。
- 不要把 API Key、密码或其他系统登录态写入任务。令牌通过安全凭据配置传递。若资料已有自己的权限，引用链接不会扩大这些权限。
- SQLite 明文存储任务，目录权限限制本机用户访问；备份和磁盘加密由部署环境负责。API 无删除功能，清理与保留期限需由用户在部署层确定。

如果今后接入既有文档工作区，正文继续由原工作区管理，任务只记录采用版本及链接。不能让两个位置同时成为同一份任务状态的权威来源。

## 本地启动与操作

Python 3.12；运行依赖 FastAPI、Pydantic、Uvicorn；SQLite 使用 Python 标准库。固定依赖版本见 `requirements.lock`，其中包括测试所需的 HTTPX。

```bash
git clone https://github.com/lyj97/muse-collaboration-connector.git
cd muse-collaboration-connector
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python app.py init
.venv/bin/python app.py serve
```

默认仅监听 `127.0.0.1:8787`。`.data/tokens.json` 中有 `codex`、`muse` 两个独立随机令牌，文件权限为 600；重复 `init` 不会替换现有令牌。令牌和数据库均列入 `.gitignore`。

在另一终端检查 Muse 的待领取任务：

```bash
.venv/bin/python client.py --actor codex GET '/v1/tasks?assignee=muse&status=queued'
```

用非敏感演示文件创建交接任务：

```bash
.venv/bin/python client.py --actor codex POST /v1/tasks --body-file examples/task.json
```

`examples/task.json` 仅为测试内容。先使用列表或详情获得真实任务 ID 和版本，再按 `examples/claim.json`、`examples/handoff.json` 的结构推进任务。真实工作使用新的 `request_id`；网络重试沿用原标识。

`client.py` 从本机凭据文件读取指定身份的令牌，不把密钥放在命令行参数中；远程连接强制 HTTPS，并拒绝跟随 HTTP 重定向。若将客户端交给 Muse 的独立环境，凭据文件只能包含它自己的 `muse` 条目，不能复制双方令牌。

运行测试：

```bash
.venv/bin/python -m unittest -v
```

测试覆盖鉴权、身份伪造、状态交接、证据要求、幂等重试、并发领取、持久化、分页及 OpenAPI 鉴权声明。测试使用临时目录，不把演示数据写入真实账本。

## 接入 Muse

接入材料和可复制的说明见 [MUSE_SETUP.md](MUSE_SETUP.md)。

实际启用还需要一个 Muse 可以访问的 HTTPS 地址。在该地址前配置 TLS、请求体大小限制、超时及必要的访问频率限制，再反向代理到本地服务。机器 API 必须能带 Bearer Token 直接访问；网页登录跳转或验证码会阻断它，不能因此取消其他业务的访问控制。

获得地址后重新导出带正确服务器地址的文档：

```bash
.venv/bin/python app.py export-openapi --public-url https://connector.example.com > openapi.json
```

其中 `connector.example.com` 是文档示例域名，必须替换成实际部署域名。不要把回环地址填给云端 Muse。仓库中的 OpenAPI 不包含任何部署实例的地址。

## 能力边界

实现包括个人自用 REST 连接器服务、接口规范、客户端与接入说明。部署者需要自行配置 HTTPS、常驻进程和 Muse 账号绑定。自动化测试验证服务 API，不连接真实 Muse 账号；Muse 端的兼容性需要在目标账号中验证。目录分发、OAuth、多用户隔离、MCP 服务端、附件存储及自动唤醒没有纳入首版。

任务没有租约超时。若负责方中断，任务会保持原状态；用户可在对应 Agent 中恢复，或使用该负责方的客户端凭据明确交接，不能让另一方静默抢占。数据库记录来源身份及顺序，但不提供防数据库管理员篡改的签名证明。

公开上架应另外完成开发者平台审核、工具分类和测试账号准备；这与个人自定义连接器接入不同。[官方开发者规范](https://platform.muse.ai/docs)

## 许可证

[MIT](LICENSE)。仓库仅包含源码、通用示例和文档；运行时凭据与任务数据在部署时生成。
