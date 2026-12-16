# Investment Compass 重启验收与数据维护

验收日期为 2026 年 12 月 16 日，时间均按北京时间记录。本轮覆盖本地完整开发环境，以及原库中唯一有财报的证券 600519。没有扩大自选股范围。

## 本轮结果

| 工作 | 实际核验 | 边界 |
| --- | --- | --- |
| 本地服务 | 浏览器经 Vite 访问 Java 和 Python。DeepSeek 真实对话返回 OK，SSE 与 MySQL 消息一致，Redis Stack 检查点可读。已清理测试线程及消息 | 密钥配置检查不代表额度可用。完整人工确认、断线恢复和投研报告生成需要另做业务验收 |
| 数据质量 | 2018-01-02 至 2026-12-15 共 2,172 根已收盘日线和 2,172 条可信估值，与项目交易日历逐日核对。问题台账关闭 106 项，保留 20 项 | 19 期早期财报缺少 ROE、营业总收入或归母净利润。另有一条 2026-09-20 旧估值口径未知，已保留并从查询中排除 |
| 财报追溯 | 104 个报告期，312 个独立来源版本，包括 103 条旧快照、104 条东财、104 条新浪和 1 份巨潮原始公告。重复导入原文后版本总数不变 | 同一报告期不同来源分别保存。版本数包含来源快照，不能用来统计上市公司更正次数 |
| 数据源 | AkShare 实际采集通过。Tushare Pro 覆盖财务指标、合并利润表、合并现金流量表、日估值、日线和复权因子 | 本机未配置 Tushare token，仅完成离线字段、单位、复权及日期对齐验证 |

打开[工作台](http://127.0.0.1:5173)，进入「数据」，输入 `600519`，选择「财报版本」中的 `2025-03-31` 可查看不同来源和原始 PDF。展开「数据质量」查看未解决项。该流程已在 Chromium 实测。

## 启动与复验

初次安装见 [README](../README.md#本地运行)。本机 MySQL 使用 3307，Redis Stack 使用 6379，Java 使用 8879，Python 使用 8002，Vite 使用 5173。开发脚本不重建已有容器。本轮保留原有容器的端口绑定，新 Compose 配置只将端口映射到回环地址。原容器的端口可能对局域网开放，勿在不可信网络直接暴露未认证的数据库。

旧库迁移前应先备份。本轮先生成了本机受限文件 `.local/backups/pre-p0-20261216.sql.gz`，已检查 gzip 完整性及 17 张表的定义，未进行还原演练。初始化脚本只操作名为 investment_compass 的 MySQL 库，对空库加载基线，已有库检查原表后应用 [V019](../sql/V019__financial_versions.sql)。原库迁移与独立临时 MySQL 空库初始化均已验证，连续执行两次均为 18 张表。临时实例已清理。不要按文件名重放早期迁移。

```bash
# 项目根目录，在已启动的本地环境中运行
python-service/.venv/bin/python python-service/scripts/check_runtime.py
# 会产生一次真实模型调用，仅在需要时执行
python-service/.venv/bin/python python-service/scripts/check_runtime.py --model
```

`/health` 用于进程存活检查，`/ready` 检查依赖及模型凭据是否已配置。模型测试创建随机命名会话，发送最小提示，核对真实响应和检查点，随后只清理本次记录。模型接口报错时，流结束帧带有 `failed=true`，用户看到可读的错误提示，错误文本不会作为助手回复写入数据库。

## 按标的维护

从 `python-service` 目录执行。第一条只读，后续命令按需选择。写入前确认目标库和日期范围。

```bash
.venv/bin/python scripts/maintain_data.py --symbol 600519
.venv/bin/python scripts/maintain_data.py --symbol 600519 --persist
.venv/bin/python scripts/maintain_data.py --symbol 600519 --backfill --start 2018-01-01 --provider akshare
.venv/bin/python scripts/maintain_data.py --symbol 600519 --original-q1 2025
```

- 只读审计检查证券登记、行情价格和成交数据、日线与估值缺口、可信来源、关键财报字段、版本时点。独立交易日历从首根日线核对至昨日。缺口须另核实停牌和退市情况。仅处理带 `[research]` 标签的问题，重复持久化不会重复登记同一日期的同类未决问题。
- 回填先获取真实数据，再按单只股票提交事务，提交后使行情缓存失效。日线和估值按指定起点至昨日更新同日记录。财报保存供应商返回的全部有效报告期。旧快照会在更新前保留。版本表仅追加变化，原始公告单独补录。没有证据时保留空值。
- 采集默认使用 AkShare。切换方式为本地设置 `FINANCIAL_PROVIDER=tushare` 并设置 `TUSHARE_TOKEN`，也可用系统设置中的 token。修改 .env 后重启 Python。命令行 `--provider` 只影响本次回填。Tushare 的市值由万元转为元、成交量由手转为股、成交额由千元转为元。两种来源的日线均使用前复权。切换来源不会自动重写已有缓存。
- 原始季报解析器目前仅支持证券代码、合并报表、人民币元和字段均能唯一识别的一季报。更正公告、半年报和年报原文还需扩展。供应商的更新日期不能证明公司发布过更正公告。

## 时点验证

历史财报只读取版本表，截止时间为查询日 15 时。仅有日期的公告和来源修订从较晚日期的次日可见。缺少修订依据时以本地记录时间为下限。旧快照采用原库创建与更新时间的较晚值。追加 `strict=true` 要求本地在截止时已记录该版本，此选项适用于财报接口。估值和复权行情仍未建立修订历史。

[贵州茅台 2025 年一季报原文](https://static.cninfo.com.cn/finalpage/2025-04-30/1223413786.PDF)披露于 4 月 30 日。合并利润表第 7 页营业总收入为 51,443,450,583.77 元。东财同一报告期的当前数据标有 2026 年 4 月 25 日更新，无法用它还原 2025 年当时的数值。已单独保留原文地址与 SHA-256。

| 验证请求 | 结果 |
| --- | --- |
| [公告日收盘](http://127.0.0.1:5173/api/financial/versions?symbol=600519&report_date=2025-03-31&as_of=2025-04-30) | 本期不可见 |
| [次日查询](http://127.0.0.1:5173/api/financial/versions?symbol=600519&report_date=2025-03-31&as_of=2025-05-01) | 只返回巨潮原始版本 |
| [严格模式](http://127.0.0.1:5173/api/financial/versions?symbol=600519&report_date=2025-03-31&as_of=2025-05-01&strict=true) | 本地当时尚未采集，结果为空 |
| [质量检查](http://127.0.0.1:5173/api/financial/quality?symbol=600519) | 返回统计、报告期及待核对项，查询本身不改台账 |

## 回归覆盖

在项目根目录执行。历史回测查询依赖上面的真实数据，其他边界测试可离线运行。

```bash
(cd python-service && .venv/bin/python -m unittest discover -s tests -p 'test_*boundaries.py')
(cd python-service && .venv/bin/python tests/test_source_circuit_breaker.py)
(cd python-service && .venv/bin/python tests/test_backtest.py)
(cd java-backend && mvn test)
(cd frontend && npm run lint && npm run build)
```

通过 29 项 Python 边界测试、8 项断路器测试、14 项回测测试、8 项 Java 测试及前端检查。另用本地 MySQL 验证 8 线程并发写入同一会话的 64 条消息，序号、消息数、令牌计数和翻页结果一致。浏览器回归覆盖主会话 123 条消息的翻页、侧栏历史、股票切换、空数据和行情周期切换。
