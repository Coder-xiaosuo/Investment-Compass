# Investment Compass 重启后的模块边界

更新于 2026 年 12 月 16 日。默认产品围绕一只 A 股的研究问题展开。用户可以选择标的、查看财务与行情、在会话中分析并打开引用来源。已移除演示看板及模拟数据回退。已有画像、设置、技术分析和历史回测仍可用，回测保留为离线研究工具。

## 代码入口和依赖

| 变化发生在哪里 | 维护入口 | 职责和依赖 |
| --- | --- | --- |
| 页面选择、布局 | [App.tsx](../frontend/src/App.tsx)、[MainArea.tsx](../frontend/src/components/layout/MainArea.tsx) | 组合页面和按需载入面板。财务或估值请求失败时展示缺失状态 |
| 对话、取消与来源页签 | [useResearchChat](../frontend/src/hooks/useResearchChat.ts)、[useSourceTabs](../frontend/src/hooks/useSourceTabs.ts) | 会话状态与来源阅读分离。流由 conversationStreamStore 管理 |
| 财务和行情展示 | [ResearchBoard](../frontend/src/components/research/ResearchBoard.tsx)、[HTTP 配置](../frontend/src/lib/http.ts) | 每次选择有效代码分别加载财报和估值。切换股票丢弃旧结果。输入不完整时不请求财报。行情页才加载图表 |
| 行情查询和计算 | [KlineService](../java-backend/src/main/java/com/xiaosuo/investmentcompass/service/KlineService.java)、[KlineAggregation](../java-backend/src/main/java/com/xiaosuo/investmentcompass/service/KlineAggregation.java) | 前者负责代码解析、缓存和数据库查询。后者只处理升序日线，周一作为周起点。日期区间查询不再被默认条数截断。缺少独立依据的量比和换手率返回 null |
| HTTP 注册与资源管理 | [main.py](../python-service/main.py)、[api/lifecycle.py](../python-service/api/lifecycle.py) | 注册会话、行情、研究、财务、画像、设置六组路由。退出时释放调度器、行情发布、取消标记绑定和连接池 |
| 对话业务和存储 | [chat_service.py](../python-service/services/chat_service.py)、[chat_repository.py](../python-service/services/chat_repository.py) | 普通消息与续流共用事件处理。存储层锁定会话行，在一次事务中分配序号、写入消息、更新标题与计数。模型调用不占用该事务。相同请求重试仍需独立幂等键 |
| 领域规则 | [disclosure.py](../python-service/domain/disclosure.py)、[signals.py](../python-service/domain/signals.py) | 仅依赖标准库。解析报告期、评估方向信号。监管截止日估算只供兼容使用。不得引入模型、数据库或 Web 框架 |
| 数据连接 | [database.py](../python-service/shared/database.py) | 一个 Python 进程共用一个 SQLAlchemy 连接池，每个事务单独获取会话。旧脚本的 shared.config._engine 仍可用 |
| 智能体组装 | [main_agent.py](../python-service/agents/main_agent.py)、[运行时指引](../python-service/AGENTS.md) | 构建时绑定模型。回测日期按任务上下文隔离。MySQL 保存业务记录，Redis Stack 保存中断现场。统一检索实验代码仍与线上资讯助手并存 |
| 研究数据 | [ResearchData](../python-service/services/research_data.py)、[标识及数值规范](../python-service/domain/market.py) | 财报、估值、行业及 K 线绑定同一代码与日期。历史查询只读本地数据，未来验证窗口只由回测评估代码读取 |
| 采集适配 | [providers](../python-service/providers)、[维护脚本](../python-service/scripts/maintain_data.py) | 适配器处理供应商字段和单位，业务服务负责事务与缓存失效 |
| 财报与质量 | [版本](../python-service/services/report_versions.py)、[质量审计](../python-service/services/data_quality.py) | 独立归档已知版本，按时点回放。查询只读，脚本显式维护问题台账 |
| 自选股 | [WatchlistService](../java-backend/src/main/java/com/xiaosuo/investmentcompass/service/WatchlistService.java)、[Python 客户端](../python-service/services/watchlist_service.py) | Java 负责新增、移除和排序。Python 保留 AkShare 采集、行情和财务入库，AI 工具调用 Java HTTP 接口 |

前端经 Vite 将基础信息初始化请求交给 Python，将其余股票、自选股、市场、监控请求交给 Java，其余 API 交给 Python。Python 通过 `JAVA_API_BASE_URL` 访问 Java，默认使用 `http://127.0.0.1:8879/api`。服务不可达或响应异常时提示用户核实操作结果。没有直接写库的备用路径。

## 历史数据兼容规则

- 自选股新增统一使用六位代码。读写兼容同一交易所的后缀。未传或空白分组仅操作“默认”组。组内重复添加保留备注和顺序。仅允许添加已登记股票，按名称操作须唯一准确匹配。空库可以先调用 Python 的 `POST /api/stock/init-metadata` 同步基础信息。
- 先备份旧库，再运行 `scripts/init_db.py` 应用 V019。历史财报读取版本表。首次回填保留旧快照，另记新采集的版本。只有公告和修订日期时，从二者中较晚日期的次日起可见。缺少修订依据时，使用可核实的本地记录时间。严格模式额外校验采集时间。回测截止点为当日北京时间 15 时。详见[验收与数据维护](p0-acceptance.md)。
- 估值接受 `akshare_stock_value_em` 和 `tushare_daily_basic`。旧快照存在动态与滚动市盈率混用及单位歧义。金额以元存储，页面按亿元展示。动态市盈率、缺失项和非正 PE、PB 均不参与估值打分。按标的和交易日回填会更新同日旧行。
- 财报缺失、ROE 不可用或技术结果无效时跳过并记录原因。行业按生效日取值，K 线只取已收盘数据，未来窗口仅用于验证。日估值和复权行情缺少完整的历史修订记录，模型也可能含有未来知识。

## 运行与兼容性

- Python 服务注册 40 个 HTTP 操作。移除旧演示、单卡解读、非流式发送与通知测试。保留 SSE、软中断、人工确认续流、定时采集和行情 WebSocket。
- [统一会话历史](../frontend/src/hooks/useConversationHistory.ts) 默认显示最新 50 条，用 `before=next_before` 向前翻页，页内升序。显式 `page` 仍从最早一页向后查。消息落库按助手消息最大序号核对。
- `GET /api/settings/internal/full` 可能返回明文配置。仅允许已配置且正确提供 `SETTINGS_INTERNAL_TOKEN` 的请求。推荐通过 `X-Settings-Internal-Token` 请求头传递。此变更取消了本机地址免验证。其余管理端点仍需部署层访问控制。
- Java 生产默认启用行情订阅。测试配置 `compass.quotes.enabled=false` 只隔离 Redis 监听器。完整人工确认流程另需 Redis Stack 和有效模型配置。
- 信号评分中的旧 JSON 字段 `profit_ratio` 仍为标的涨跌幅。命令行用 `avg_asset_return` 标明含义。SELL 后标的下跌可同时出现方向命中和负的标的回报。

## 离线回归

在项目根目录执行。Java 使用 JDK 21，Python 使用已安装依赖的 3.11 以上环境。

```sh
(cd python-service && .venv/bin/python -m unittest discover -s tests -p 'test_*boundaries.py')
(cd java-backend && mvn test)
(cd frontend && npm run lint && npm run build)
```

[Python 边界测试](../python-service/tests/test_boundaries.py)覆盖路由范围、内部配置鉴权、会话计数、事务回滚、中断续流、时点隔离和领域依赖。[Java 聚合测试](../java-backend/src/test/java/com/xiaosuo/investmentcompass/service/KlineAggregationTest.java)覆盖跨年周线、月线取数和缺失指标。[Python 数据回归](../python-service/tests/test_research_boundaries.py)覆盖指标解析、时点与跨服务错误处理。[Java 自选股集成测试](../java-backend/src/test/java/com/xiaosuo/investmentcompass/service/WatchlistIntegrationTest.java)使用 H2 验证 SQL 与接口。SQLite 测试主动去掉 MySQL 专属锁语句，不能验证真实并发锁行为。

## 待验证的业务风险

1. 已验证真实对话、消息并发分页、Redis 检查点和本地历史查询。完整人工确认、跨进程恢复以及嵌入模型检索仍需独立验收。
2. 扩展原始公告与更正公告采集，验证更多股票和报告期，统计每个回测窗口的样本覆盖与跳过原因。
3. 核验 Tushare 实际权限并比较同日指标口径。补充证据校验、引用定位和可复现实验。
