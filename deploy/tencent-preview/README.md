# 观澜腾讯云运行与数据交接

2026-12-27 更新见[工作台验收](../../docs/WORKBENCH_QUALITY.md)与[版本核验及回退](../../docs/RELEASE_VALIDATION.md)。生产入口从构建目录发布，保留仍在使用的旧哈希资源。

交接时核对[三轮补采与收盘](../../docs/QUOTE_CADENCE.md)、[资讯投递](../../docs/NEWS_DELIVERY.md)、[模型额度与队列](../../docs/MODEL_QUEUE.md)。验证最新交易日时分别查成交、估值和交易所融资明细。归档补采的第 40 秒重试沿用既定共享预算。核对定时任务时同时检查已加载单元和磁盘副本。

腾讯云网站由 `ashare-preview-web.service` 提供，Nginx 监听云服务器的 `127.0.0.1:8769`。通过 SSH 将该端口转发到本机后访问。GitHub 的 `backup/tencent-cloud` 分支记录最近一次同步结果，部署时另核对线上文件哈希。

| 部署位置 | 内容 |
| --- | --- |
| `/srv/ashare-radar-preview/public/` | 对应仓库 `web/` 的静态页面及公开数据入口 |
| `/srv/ashare-radar-preview/private-admin/` | 对应 `web/admin/`，通过账户服务检查访问权限 |
| `/opt/ashare-radar-preview/deploy/tencent-preview/` | systemd 运行的 Python 脚本和 Nginx 配置 |
| `/opt/ashare-radar-preview/runtime/` | Python 共享模块、工作目录和研究输入 |
| `/var/lib/ashare-radar-preview/` | 服务虚拟环境、运行状态、SQLite 库与数据输出 |
| `/etc/systemd/system/` | 生效的单元和 drop-in |
| `/etc/ashare-radar-preview/` | 由 systemd `LoadCredential` 读取的服务器凭据文件 |

## 定时任务

所有时间均为北京时间。云端的本地统计模型使用固定训练产物，`RADAR_ALLOW_TRAINING=false`。训练与调参在本地完成。

| 工作 | systemd 单元 | 时刻 |
| --- | --- | --- |
| 个股大股东与指数基金 | `ashare-ownership.timer` | 每天 09:23、12:49、16:58、19:38、23:13，约在第 49 秒启动。晚间核对名册和港交所原表，周日晚补查变动历史 |
| 境内行情与当日分时 | `ashare-preview-relay.service` | 盘中六个宽基指数预留四次，其他指数与个股各两次，每 60 秒至多六批，实际发起时间受共享预算和源端冷却影响 |
| 即时资讯及 MiniMax | `ashare-preview-news@collect.timer`、`ashare-preview-news.path` | 每 5 分钟第 22 秒采集，辅助渠道在分钟尾数为 1、4、8 时轮换。收到新条目或补齐正文后唤醒分析。 |
| 快讯补充频道 | `ashare-news-context.timer` | 每个十分钟区间的第 1、5、7 分钟第 22 秒各查一个频道。同花顺、华尔街见闻与新浪轮换，同一时段复用已取得的待选稿，按额度和压力合计收录上限为 4、6、8 或 12 条。高优先级行情任务可以占用时隙 |
| ETF 报价 | `ashare-etf-liquidity.timer` | 交易时段每分钟第 16、46 秒合查沪深。若单边缺失或显著低于近期覆盖，短时切回分市场轮询，保持每轮至多一次请求 |
| 套餐采样 | ashare-model-plan.timer | 常态每 30 秒唤醒。若近五分钟没有模型请求且缓存不足 85 秒则跳过，当期有效读数最多沿用 150 秒 |
| 日线、成分及观察数据 | `ashare-preview-daily.timer`、`ashare-preview-reference.timer`、`ashare-preview-model.timer` | 盘后分批采集收盘数据，交易日 07:41 和 08:41 补上一交易日缺项。盘中每五分钟保留对应分钟的真实观测与新闻因子 |
| 趋势观察与简报 | `ashare-trend-observations.timer`、`ashare-trend-brief.timer` | 每五分钟从日线缓存生成完整趋势和申万首屏。10 日简报按北京时间周一至周五 07–08、20–23 时的第 12 和 42 分钟 17 秒检查，周末 10:12:17、15:12:17 补缺。相同交易日已有通过校验的简报时跳过调用 |
| 盘后研究数据 | `ashare-cloud-research.timer` | 工作日 17:26、19:38、21:22，程序再次检查是否为交易日 |
| 上市公司公告 | `ashare-company-announcements.timer` | 盘中每 5 分钟查最新一页，在分钟尾数 2、7 的第 22 秒运行。盘外每 5 分钟错开采集并按需分页核对 |
| 研报目录与摘要 | `ashare-research-report-collect.timer`、`ashare-research-report-summary.timer` | 盘中偶数分钟第 52 秒收集目录，每日 08:42、12:22、15:27、18:27、21:27 的第 49 秒复查滚动七天。摘要独立排队 |
| 研报正文与页码 | `ashare-research-report-index.timer` | 每小时第 1 分钟起每 3 分钟一次，第 8 秒触发。按交易阶段调整单批数量 |
| 港美指数收盘核对 | `ashare-global-indices.timer` | 按市场当地时间收盘后核对。北京时间周一至周五 09:03:27 补查缺失的美股日线，已有完整日线的美股指数跳过。保留每天 12:18:43 和周末 09、15、19、23 点的 21 分 43 秒补查。港股和美股的盘末分时与正式日线分别监测，正式日线等待窗口分别到北京时间 23:30 和 12:25 |
| 基金份额与估值 | `ashare-etf-share-moves.timer`、`ashare-fund-valuation.timer` | 复用早间已核对的 ETF 同日份额及净值。周一至周六 09:19:41 用本地数据刷新筛选，保留原有时段。只补缺值，净值须能匹配同日收盘价，不改写采集归档。 |
| 港股和美股分时 | `ashare-global-intraday.timer` | 按交易所当地时段更新，休市时保留最近一场有效分时 |
| 市场简评 | `ashare-market-reading.timer` | 09:31、11:30、13:01、15:00，同时检查快速行情变化和重大事件 |
| 个股分时与日线 | `ashare-stock-minute-midday.timer` | 盘中奇数分钟第 52 秒和尾数为 6 的第 22 秒各预留一次机会。优先补近期查看过的缺口，每十分钟至少一次机会用于日线或估值历史。午间和盘后先检查上游是否已发布，再决定是否全量回补。保留 19、20、21 时复核。 |
| 指数分钟补采 | `ashare-minute-recovery.timer` | 盘中分钟尾数为 3、9 时在第 22 秒启动，非交易时段每分钟第 55 秒检查 |
| 交易所板块分钟补采 | 同一计时器的空闲时隙 | 核心指数已覆盖后，20:03 至次日 08:25 用主源 `idx_mins` 分批核对，每批最多 16 个，和指数共用每分钟一次的预算，避开晚间集中重试 |
| 个股与板块分钟补采 | `ashare-stock-minute-midday.timer` | 午休 11:36:07 与 12:12:34，随机延迟最多 4 秒，避开第 55 秒的指数补采 |
| 盘后缺口补采 | `ashare-market-gap-recovery.timer` | 工作日 19、20、21 点第 23 秒，随机延迟最多 6 秒，避开整点并发 |
| 历史快讯采集 | `ashare-training-collect.timer` | 09:00–16:00 每十分钟在奇数分钟第 19 秒处理一个窗口，其余时段每分钟第 07 秒处理一个窗口 |
| 历史快讯标注 | `ashare-training-label.timer` | 每批结束后等待 1 分钟再处理下一批，每批最多 32 篇；随机延迟最多 5 秒 |
| 私有数据集导出 | `ashare-training-export.timer` | 每小时第 47 分钟 |

从旧版迁移时，用 `systemctl disable --now ashare-preview-news@analyze.timer` 停用即时分析时钟，再用 `systemctl mask ashare-preview-news@analyze.timer` 屏蔽该实例。安装新版程序和路径单元后，执行 `systemctl daemon-reload` 和 `systemctl enable --now ashare-preview-news.path`。已经启用的路径单元用 `systemctl restart ashare-preview-news.path` 重新监听。正在处理的分析批次可以自然结束。

行情调度使用 `relay-active.json`，离线回放也读取此文件。盘中第 04、34 秒请求个股。第 10、40 秒只请求上证指数、深证成指、创业板指、沪深 300、中证 500、科创 50。第 28、58 秒按原轮换请求包含上述六个指数在内的指数和交易所板块。正常目标为六个指数平均 15 秒一次，其余行情维持半分钟一次。额外批次不推进轮换游标。实际发送受全站滚动配额和行情采集器每 60 秒 6 批双重限制，进程重启沿用闸门记录。共享额度、慢请求或上游限流可推迟或跳过请求，遇到截断时按原有分批策略采集。午休和收盘后各保留一次收尾，通常在 11:30、15:00 的第 33 秒和第 41 秒分别请求指数和个股，共享限流仍然生效。简评保留原排期并等待该分钟的最后一轮数据，下一次定时检查即使仍缺数据也按实际时点处理。其余午休和盘后时间暂停实时行情请求。前台浏览器盘中每 15 秒检查一次行情，约在第 04、19、34、49 秒读取。分时曲线沿用最新报价，每 30 秒校对一次指数分钟文件。隐藏标签页停止轮询。

盘后检查、重试与对照脚本见[行情发布复查](../../docs/QUOTE_CADENCE.md)。采集器与补采任务共用 `relay/minute-observations.sqlite3` 和 `asset-research/research.sqlite3`。`collector_db.py` 使用 WAL（Windows 本地测试跳过）。不同任务设独立写锁等待上限，短任务遇到 `database is locked` 时按退避重试，不再直接失败。补采任务仍服从 systemd 定时器与 `relay/rate-gate.json` 共享额度，不在脚本内绕过调度或提高请求频率。

重采优先级由 `recovery_priority.py` 统一记账，账本独立于业务库（`recovery/gaps.sqlite3`）。评分为「数据类别权重 × (1 + 3 × min(遗失时长, 7 天) / 7 天)」：行情 100、公告 24、研报 22、资讯 20，因此刚出现的行情缺口也永远排在遗失最久的资讯、公告、研报之前；同一类别内遗失越久分数越高，满 7 天后饱和。缺口首次发现时间持久化，补齐后标记已解决，重新出现则从新时间起算。

各类采集器在自己的下一个定时窗口按分数取任务：指数分钟补采、个股分钟补采和盘后日线补采优先处理最老的行情缺口；资讯历史重查、公告旧日期补齐也按老数据优先。新研报积压时，四篇的常规摘要批次为符合处理条件的老稿预留一篇，重试队列另外核对。当某个行情缺口超过 15 分钟仍未补上、且最近 10 分钟内仍被观察到时，非行情的**补采**窗口让出一个轮次（最新数据采集照常），连续让出 2 次后强制执行，避免饿死。`/data/health.json` 的 `recovery_priority` 字段公开当前队列与策略，便于核对优先级是否生效。`ashare-request-usage.service` 因 `ProtectSystem=strict` 只放开自身的 `request-usage/` 目录，需通过 `ashare-request-usage.service.d/50-recovery-priority.conf` 把 `recovery/` 追加到 `ReadWritePaths`；其余采集服务已可写整个 `/var/lib/ashare-radar-preview`。另外 `stock_minute_recovery.py` 的板块重投影读游标与盘后审计写入可能相遇，写截面与整轮重投影都用 `retry_locked` 幂等重试，避免长任务因一次 `database is locked` 整体失败。

盘中在偶数分钟第 22 秒采集快讯，奇数分钟的同一时隙留给补充频道与指数分钟补采。公告和研报目录轮流使用第 52 秒的时隙。个股和板块缺失的上午分钟在午休时增补。公告以首屏增量为主，另有完整分页补查。公告摘要由独立服务检查新增记录，沿用原有摘要和更新时间，直至有新的摘要可发布。

### 采集限额与缺口维护

行情、资讯、公告、研报和补采通过主接口采集。服务只挂载主接口的 `primary-data-token`，部分单元通过 `50-primary-data.conf` 加载。主源无数据时沿用各任务的补采规则，主凭据缺失时停止该次请求。历史回执中的 `backup` 与旧版数据标识保留用于回看。

主接口的采集任务共用 `relay/rate-gate.json` 和文件锁。每次发送前在锁内核对最近 60 秒的请求，合计最多 100 次，重试也占用额度。行情正常时相邻批次至少间隔 5 秒，涉及其他业务时至少间隔 6 秒。10 分钟内连续累计 2 次明确实时 429 后，行情间隔增至 10 秒，3 次及以上增至 15 秒。旧限流记录退出窗口后逐级恢复。供应商指定的更长冷却仍然有效。

夜间历史采集任务只在连续两次都是历史日线或净值补采时尝试 3 秒间隔。适用时段为北京时间 19 至 21 点各小时的第 30 到 58 分钟，以及 22:00 至次日 08:30 前。上次请求须在 1.8 秒内成功，最近 3 分钟记录须无失败，最近 10 分钟无实时接口限流，最近 60 秒内全站请求数须低于 16。切换到其他任务恢复原间隔。补采还会检查管理员上限并留出 3 个名额，盘中与紧急补采优先。

工作日 19:22、21:08 单独核对同花顺板块日线。当时未发布时在 19:43、21:39、23:09 再查。个股分钟补采在两次定点核对前 8 秒至开始后 18 秒之间停止发起新请求，期间释放网络锁。只对当日、日期一致且通过校验的有效回包更新收盘报价。

独立定时器 `ashare-minute-recovery.timer` 查找交易所指数在已结束交易分钟中的缺口，每 60 秒最多向 `idx_mins` 请求一个标的的真实 1 分钟行情。任务按日、标的持久化，午休可补上午数据，盘中空返回会退避，跨日继续处理。补点在同一私有 SQLite 库的 `minute_recovery` 表中分别保存源时点和实际取得时间。网站用 `/data/minute-recovery.json` 填补当日分时，相同分钟优先显示已采集的实时报价。下个交易日开盘前，页面可显示带日期的上一交易日完整曲线。开盘后等待当天数据，原始实盘观测和当时已保存的模型输入可独立复核。

资讯每轮仍只请求一次。常规窗口回看水位前 3 小时，每 2 小时借用一轮检查过去 24 小时。在窗口积压时兼顾最新快讯，持久化的拆分队列继续处理触顶和异常窗口。同日标题相同且正文有变化的快讯分别保留。

在服务器上运行以下只读命令核对共享计量及工作进程日志。

```sh
cd /opt/ashare-radar-preview
PYTHONPATH=runtime /var/lib/ashare-radar-preview/venv/bin/python deploy/tencent-preview/collector_health.py --since today
journalctl -u ashare-minute-recovery.service --since today --no-pager
```

管理员仪表盘将行情请求和可见报价分开统计。`quote_attempts` 记录盘中各次实际请求的结果、空包及耗时。`publication_timing` 对同一标的、同一场次的递增行情时点，使用文件就绪时间计算发布间隔。原时点重发不算更新，午间休市不算停顿，估算板块单列。统计服务重启时从 `request-usage/quote-histograms.json` 读取当日合计，标的明细只保留在内存。盘中另计当个半日已观测标的在近 60 秒内有源报价的数量。这些统计未包含访客浏览器轮询和网络耗时。

共享计量中的 `starts_last_60s` 是当前滚动窗口，`peak_60s` 是计量开始以来的最高值。`apis` 按接口记录累计发送、完成结果、本地延后和传输异常，`recent` 保留有限的逐次耗时样本。日志中一次资讯调度遇到冷却不一定向上游发出了请求。引用 429 或失败率时应区分有供应商返回码的请求、HTTP 错误、传输异常和本地延后，并注明计量时段。新计量启用前的历史日志没有 DNS、连接或读取阶段的逐次归因。

盘后研究复用现有行情校验、估值风险指标、个股模型和持仓聚合、ETF 数据及预测台账模块。成分按日期记录并轮换刷新。资金流以主接口 `moneyflow` 的实际盘后回包为准。研究投影记录发布时刻、市场覆盖和各子任务状态。订阅接口或数据迟到会体现为待更新，日后按同一时间口径继续处理。

### 板块目录启动与成分回退

`ashare-sector-directory.service` 启动时读取历史种子，随后按交易日继续向主数据源核对成分。服务保留 300 MiB 内存上限。启动时只留下成分代码、名称和权重，以及名单日期、数量和完整性信息。只有完整且日期有效的来源能产生就绪名单。历史快照缺损时，日志中的 `sector_seed_skipped` 会标出被跳过的文件，现有名单和实时采集继续工作。

启动优化使用当前生成器的两种布局。带两格缩进的 `dashboard.json` 按板块读取，紧凑的 `view.json` 只解析板块数组和根级字段前缀。其他排版沿用完整 JSON 解析。变更看板字段顺序或序列化方式后，可用 `python3 -m unittest tests.test_cloud_sector_members` 复核读取与回退，再对比实际种子文件生成的成分名单。通过 `systemctl show ashare-sector-directory.service -p MemoryPeak -p MemoryMax -p NRestarts` 核对换版后的内存高峰和自动重启次数。

### 基金及指数逐日 PE 与股息率

- 详情用 `/data/cycles/fund/159593.SZ.json?view=valuation` 读取 `daily_valuations`。历史图复用同一数据包。历史图和研究助手共用已标注来源的估算，不改写估值排名、基金派息或原始披露。场内基金按明确的跟踪代码映射，场外基金还核对指数公司产品名录、成立日期与基金公司。关联同一产品的其他份额须同时匹配名称、成立日期、基金公司、类别和风格。
- [中证指数](https://www.csindex.com.cn/zh-CN/indices/index-detail/930050)的历史 PE 采用滚动口径，股息率优先使用[官方指标表](https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/indicator/930050indicator.xls)的 D/P2。前期缺报时，根据同币种价格指数和全收益指数估算年度现金股息，依据见[沪深 300 编制方案 4.6 节](https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/indices/detail/files/zh_CN/000300_Index_Methodology_cn.pdf#page=7)。中证的配对需通过近期官方值复核。[国证指数](https://www.cnindex.com.cn/)只使用编制方案确认的配对。估算要求一年内至少有 210 个共同交易日，遇到断点重新累计。短期缺口最多采用过去 12 个自然日内的官方值按点位折算。
- 国证按 33 组已核对的指数代码配对。399 系列校验 `.SZ`，970081、970083 和 980081 校验 `.CNI`。港股和跨市场基准分别按对应交易日检查，不能从 A 股休市推断港股也休市。
- 标普 500 仅匹配场内目录中跟踪代码为 `SPX.OTH`、指数名一致的基金。原始数据取自[道富指数特征](https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-sp-500-etf-trust-spy)，用 Price/Earnings 和 Index Dividend Yield，排除预测市盈率与 SPY 的分红。两项各自按美股收盘和上次披露日期补短缺口。
- 研究助手通过 `research_curve_facts.py` 只读访问已发布的基准序列。用户指定日期时仅返回该日。明确要求官方值时排除推算。问“持仓”时只查基金披露组合。
- 基金持仓估算按报告期末的股票市值分配权重。从实际披露日和基金成立日中较晚者开始，到下一期披露前或报告期结束后第 140 天为止。正 PE 取加权调和平均，股息率取加权平均，两项分别要求覆盖披露股票市值的 70%。股息率缺失和明确为零分开处理。跟踪指数、持仓估算和基金实际分红各自独立。
- 私有目录 `asset-research/issuer-series` 属于站点服务用户，权限 0700。首次部署先创建。北京时间工作日 17:23、21:58 及周二至周日 06:31 由 `ashare-daily-valuations.timer` 更新，优先发布常用指数。历史报告由 `ashare-holding-archive.timer` 在 00:14、03:11 和 20:03 分批读取。沿用主接口的共享限流，分组分页保持原始回执，断点保存在 `reports/coverage-季度.json`。磁盘剩余不足 8 GiB 或进入交易时段时暂停。用 `journalctl -u ashare-daily-valuations.service -u ashare-holding-archive.service` 核对实际覆盖和日期。

- `ashare-valuation-history.timer` 同步[恒生指数公司日报](https://www.hsi.com.hk/en-hk/index-resources/index-reports/)。`asset-research/valuation-history/hsi-daily-pe.json` 按交易日保存官方 PE、股息率和收盘点位，每轮最多补四份缺报。旧月末数据来自指数月报及港交所统计年鉴。恒生科技保持月度披露。
- 恒指估值的 `points` 只含披露值。图表单独读取 `estimates`，每项为交易日、估算值、基准日。假设盈利、股息及成分结构稳定，估算 PE 与点位同比例变化，股息率与点位按反比变化。首期股息率基准来自[港交所 2014 年统计年鉴](https://www.hkex.com.hk/-/media/HKEX-Market/Market-Data/Statistics/Consolidated-Reports/HKEX-Fact-Book/HKEX-Fact-Book-2014/fb_2014.pdf#page=42)。缺基准收盘点位或间隔超过 62 天则不估算。首月基准见[港交所统计年鉴第 34 页](https://www.hkex.com.hk/-/media/HKEX-Market/Market-Data/Statistics/Consolidated-Reports/HKEX-Fact-Book/HKEX-Fact-Book-2015/fb_2015.pdf#page=36)和[2014 年度收市指数](https://www.hkex.com.hk/-/media/HKEX-Market/Market-Data/Statistics/Consolidated-Reports/Annual-Market-Statistics/c_2014-Market-Statistics.pdf#page=7)。财报或换股期间偏差可能增大，估算不进分位或排行。

#### 持仓归档的完成条件

- 两个估值服务按只读事务读取股票库。系统允许 SQLite 在同一目录维护 WAL 辅助文件，主数据库、采集锁和状态文件仍受只读保护。遇到暂时的锁冲突时，先短暂重试。
- 历史任务按季度记录 collecting、building、deferred 和 published。只有最后一个状态表示本季曲线已发布。完成批次不重新下载。核验季度库的 reports、rows、pe_days、dv_days、last，并在公开基金详情中确认实际覆盖日期。最近两个报告期与历史任务复用同一把写锁。
- 历史行情和披露分别按各自日期取用。新季度没有满足覆盖要求的组合时，该基金原有季度的披露仍有到期日，不能据当前持仓反推旧季度。

### 个股与指数持仓动向

[股票目录](https://mystockmarket.online/#stocks)的“前三大股东动向”按实际交易日筛选近 120 天记录。按市场、股票搜索词、买入与卖出筛选，点选一笔可定位到对应股东和交易日期。区间披露及更早交易的新公告仍在个股页展示。

个股研究页的“大股东动向”使用最近可核实的一期名册，按股数取前三名，同名股东向上期完整名册追溯。上期没有列示时不填零。并列第三按原表顺序保留三人。A 股优先使用主源 `top10_holders` 总股本口径，冲突或新上市时核对独立的股东排名和报告类型。港股按最近披露的主要股东权益列示，名册不足三人时按实际人数展示。控制关系可能重复披露，同一持有人不同普通股类别才合并，比例分母存疑时不合计。名义持股账户不追溯实际买卖人。

近期变动按披露日期或可得的事件日期取近 120 天，交易时点与披露日期分列。核对主源 `stk_holdertrade`、[股东增减持](https://data.eastmoney.com/executive/gdzjc.html)、[上交所](https://www.sse.com.cn/regulation/supervision/change/)与[深交所](https://www.szse.cn/disclosure/supervision/change/index.html)人员变动表及公司公告。交易所人员表覆盖有限，只取能对应到前三名的本人买卖。相同股东、起止日、方向和数量去重，价格冲突不估算。增减持区间不摊入每日，期末股数差、更名及非交易过户不计为市场成交。港股从公开权益汇总回查[港交所申报表](https://di.hkex.com.hk/di/NSSelectCorp.aspx?src=MAIN&lang=ZH)，仅在核实实益拥有人、证券、方向、交易日、股数、港币和均价后计算港元金额。金额均为股数乘披露均价，未计费用。没有披露时不能推断未发生交易。

指数入口只统计跟踪该基准的境内 ETF 与成分股基金持仓。使用相邻交易日的份额和当日单位净值，剔除折算或疑似折算，逐只估算后合计。图表最多展示最近 20 个可比观测日，同时列出净值覆盖及份额覆盖。境内基金公告给出的季报申赎另列。公募按报告期基金代码和成分股统计，社保、养老复用重要持仓的同口径组合配对。成分股样本取报告期当月的已验证权重清单，未取得清单时省略该项。

采集独立于报价循环。安装 `ashare-ownership.service` 和同名计时器后重载 systemd，确认 Nginx 两个入口都包含公开路径规则，再启用计时器。服务使用既有主源凭据、共享限速与用量数据库。初次拉取及每月港股名册核对需要分页。夜间分批回查港交所原表，已核实的表单逐份保存。上游失败时保留已有数据及原日期，单项失败写入服务日志。排查时可运行以下命令。

```sh
systemctl list-timers ashare-ownership.timer
journalctl -u ashare-ownership.service --since today --no-pager
python3 -B -m unittest discover -s tests -p test_ownership.py
```

私有缓存位于状态目录的 `asset-research/ownership`。公开输出为 `quote-output/ownership/{activity.json,catalog.json,stock/<代码>.json,index/<基准>.json}`，Nginx 仅提供相应的 `/data/ownership/` JSON 路径。使用服务同一 Python 环境运行 `ownership.py --cached` 可以离线重建。验证时用 `--private` 和 `--output` 指向隔离目录。研究助手只读取已发布卡片，简单问题直接返回股数变化图或 ETF 日序列，复合问题通过标的查询读取披露资料。

### 沪深分时资金

- `ashare-order-push.timer` 每半天维护沪深两路推送。校验后把各自最新观测保存在私有目录 `/run/ashare-order-push`，另按交易日保存最接近整分钟的有效推送。两路时间相差最多 12 秒且各自新鲜时允许合并。单边数据不发布。
- `ashare-order-flows.timer` 启动资金采集，交易时段每分钟第 6、36 秒先读取一次[东方财富 H5 资金流向](https://emdatah5.eastmoney.com/dc/zjlx/index)的沪深重要指数列表，两市合计只选上证指数和深证成指。分时按完整分钟采集，日表只合并两市共同日期，常规请求失败可用[东方财富数据中心](https://data.eastmoney.com/zjlx/dpzjlx.html)的同口径数据。遇明确限流或拒绝时暂停该连接的请求。午休和收盘后有短时重试。15:01、15:02、15:04、15:12、15:32、16:21、18:21 重新核对收盘分时及日表，已发布数据无变化时保留原来的采集时间。收市后在 `quote-output/capital-flows/intraday-archive/交易日.json` 归档。该任务不使用主行情接口额度。首次部署时确保 `quote-output/capital-flows/` 已由盘后资金任务创建。
- 研究助手的 `flows` 只读技能和总览共用分档快照。简单查询不调用模型，复杂问题仍可选择其他材料复核。历史按日表中的交易日期核对归档。收盘核对未完成时明确标识，只有净额时不借用较早的流入、流出总额。个股、板块、北向资金不套用沪深两市合计。多日查询优先读取 `capital-flows/order-history.json`。该文件在同一次日表请求中保留两市日期交集，每天只取一笔净额。页面 `intraday.json` 仍仅携带 20 天。完整数据计算区间合计，有缺失则明确标明已知小计、实际与应有交易日数和缺口。本周按沪深交易日历截取。三类资金分开标明来源、日期、币种和缺项。
- 检查 `/data/capital-flows/intraday.json` 的 `date`、`snapshot.source_times` 和 `snapshot.as_of`。金额为人民币元。主力为超大单与大单合计，五列不重复相加。`points` 为当日累计净额，`samples` 为实际快照，`history` 为最近 20 个已收盘交易日的每日净额。缺报不写零，日切不沿用昨日快照。只有同一时点的净额时，流入和流出栏留空。缺报分钟保留直线连接，滑动时注明缺失。浏览器优先读取本站文件。仅当分时卡片位于可见区域、处于交易时段且云端快照与分钟数据都落后超过 60 秒，才会直连东方财富 H5 的两个固定公开接口。第三方可见访客网络地址。请求不带登录凭据和来源页面，结果只保留在当前页，恢复后自动使用云端更新。原 `capital-flows/overview.json` 继续按主接口个股数据和港交所南向数据独立核算。

### 指数走势下的资金读数

- `index_orders.py` 复用 `order_session.py` 当轮取得的公开指数表。六个指数共用这一次读取，先发布可用行情。沪市和深市分别使用上证指数和深证成指对应的资金口径，创业板指、沪深 300、科创 50、中证 500 使用各自的代码和档位。各指数覆盖存在交叉，不能直接相加。
- 每个整分钟最多补一次合并快照。缺项或观测偏离整分钟超过 15 秒时，先尝试数据中心的批量数据。若该接口断线，当轮不再追发，后续退避期间遇缺口才在第 12 秒复查 H5 指数表。拒绝或限流时暂停请求，不切换渠道。半分钟采样、超时或首批已齐时不复查。补到的观测必须对应同一代码、名称、日期和分钟，保留实际时间，累计买卖金额不能倒退。
- `/data/capital-flows/index-orders-sh000300.json` 为沪深 300 示例。公开文件只允许上述六个指数。每条 `samples` 以实际交易时间开头，依次记录超大单、大单、中单、小单各自的累计买入和卖出，单位为人民币元。按最接近的半分钟归组，同组保留最后一次观测，禁止叠加累计快照。指数表延迟超过 15 秒或无对应数据时，沪市和深市可分别使用已有的同代码推送或备用快照，仍需核对交易时刻和各档金额。午休和盘后报价时钟截到相应收盘时间，保留原始 `source_time`。切换交易日清空当日样本。
- `history` 按交易日保留最多 252 行。日期后依次为主力、超大单、大单、中单、小单净额。收盘快照通过五档日净额校验后才附加八个买卖数，日表更正时再次核对。15:01 起复用已有收盘请求，每轮最多补一只缺少日表或待核对的指数。历史仅有净额时，买入和卖出显示为缺失。
- 总览的 `index-orders.js` 只加载所选指数。分时默认展示 1 分钟红绿双向柱，买入向上、卖出向下，净额为买入减卖出。计算使用相邻整分钟附近的累计买卖金额之差，标明实际采样起止时间。每端距整分钟不超过 15 秒，完整柱的实际跨度限制在 45 至 75 秒。当前分钟有半分钟观测时会显示“形成中”，下一次有效整分钟采样会替换该值。上午和下午各有 120 个分钟位置。首分钟含开盘成交。缺少任一端、跨午休、日期不符或对应档位累计额回退时，不绘制该分钟双向柱。如有已核验的分钟净额，改用浅色单柱并提示“仅有净额”。可切换“分钟净额”统一对比。两者均缺时保留缺口。
- `index_order_minutes.py` 在 15:12、15:32、16:21、18:21 核验六个指数，另在 19:08、20:08、21:08 复查缺口。私有回执在 `relay/order-minutes/交易日`，包含指数对的原始响应、收盘样本和覆盖统计。重跑复用核验通过的回执。沪深两市实采推送仅在金额与相邻样本顺序一致时补入空档。收盘日表修订时重新验证，不通过的净额撤下待补。
- 对于缺少连续买卖采样、但有完整分钟净额的交易日，可以用 `scripts/restore_index_minute_nets.py 交易日 原始响应目录 当日资金文件目录 独立暂存目录` 生成待审核文件。原始文件为东方财富 `getZJLKXData` 的双代码响应，文件名为 `代码1-代码2.json`，代码采用 `sh000001` 格式。每组 A 和 B 都需要 A+A、B+B、A+B 三份独立响应。按同一指数两倍合计还原自身累计净额，再以不同指数合计核对全部 240 个时间点和五档金额。校验日期、档位关系、收盘日表后才附加 `minute_net`，原始累计买卖不变。脚本只写暂存目录。
- `minute_net.points` 依次为分钟末时间、主力、超大单、大单、中单、小单累计净额。浏览器用相邻累计值之差绘制当分钟带符号的净额，首分钟包含开盘成交，13:01 与 11:30 的累计额相减。纯净额图仅显示净流入或净流出。新交易日清空这个可选字段，连续的真实买卖采样优先于净额图。
- 切换“累计”时按上图所选时刻向前匹配 60 秒以内的观测。日线按上图交易日期匹配。盘中可见的指数资金卡云端数据落后超过 60 秒时，浏览器可共享上述公开指数表的只读回退请求，午休不计入延迟。临时观测只保存在页面内存中，恢复后同一半分钟优先以服务器发布值为准。切换到港美指数或市值视图后不再请求该指数的资金文件。

### 研究助手只读工具与复核

- 查询一组标的的历史指标时，按提问顺序逐个解析，名称有歧义时提供确认按钮。确认后继承日期和其余标的。未匹配、无历史和无指标分别展示。直接读数与计算不调用模型。可运行 `python3 -B -m unittest discover -s tests -p 'test_research_metric_answers.py'` 验证。
- 名称没有精确匹配时，从站内指数、板块、股票和基金目录查找仅差一个字的名称。数字必须相同，代码不做模糊替换。没有相近项时询问全名或代码。用户可点击按钮，也可回复名称、代码或候选顺序。多个并列选项需明确选择。短追问沿用同一会话最近的标的、时间、指标和官方口径，兼容旧版缺项提示。压缩后在保留的最近问题内重建查询，忽略摘要中的推测。
- 中概互联网通过场内目录核对 H30533.CSI 的跟踪关系，按香港或美国任一市场交易的日期取样。均值和分位使用全部有效观测，分位表示不高于所选读数的样本占比。缺失值与估算值分开标注。单标的单指标的日线折线图在 1,500 个日期以内保留逐日读数。超过 420 个点时，预览仍使用 `points`，其余日期由 `other_days` 补齐。更长区间和多图只对绘图采样，并显示「图示抽样」。
- 图表和样式就绪后，浏览器发送 `X-Guanlan-Views: 1`。资源未就绪时，服务端给指标折线附上等距取样的走势简图。旧标签页也能看到简图。加载失败自动重试一次，手动重试直接使用当前回答中的数据。图表数据随所属账号的进度字段保存，简图只用于传输展示，模型上下文和压缩输入仅包含问答文字。
- 站内简单查数直接读取已发布数据。复杂问题可选用 `resolve_asset`、`read_series`、`calculate` 和 `lookup`。用户选择「仅站内」、限定只读当前材料或身处控制台等私有页面时不提供网络搜索。
- [公开检索与审查](../../docs/ASSISTANT_SEARCH.md)由 `research_search_policy.py`、`research_public_sources.py` 和 `research_inquiry.py` 实现。可用时提供 `web_search`，每轮最多检索两次。只把合规的主题词交给固定检索服务。网页材料只进入没有工具权限的整理与独立核验请求。最终回答须通过原句、日期、单位、方向与引用检查。原文片段、模型内部消息和检索响应不写入对话档案。
- `research_guide.py` 依据站内已解析标的、指标与曲线产生定位目标。浏览器由 `assistant-guide.js` 再次校验，跨页时只暂存一次性站内位置。新增目标时同步检查两端的路径与指标集合，用 `python3 -B -m unittest discover -s tests -p 'test_research_guide.py'` 和 `scripts/check_assistant_ui.py` 验证定位、标注与返回。
- 控制台的调用统计中单列「研究助手 · 联网检索」。正文整理与核验分别计入回答和复核。需要停用检索时，在助手进程环境中设置 `GUANLAN_WEB_SEARCH=0` 并重启助手。修改公开来源清单时同步更新浏览器的精确域名集合并执行 `python3 -B -m unittest discover -s tests -p 'test_research_public_search.py'`。
- 同一轮里，标的解析到代码后按来源、指标、日期区间和估算口径复用。新问题重新读数。近一个月从上月同日之后算至截止日，近 20 个交易日单独按交易日历取样。缺失值不补零，次日比较按下一交易日配对，缺一日不向后跳。
- 对于只用本站资料的提问，样本完整且只问统计值时，自动档可直接返回复算结果。用户指定回答档位时，调用回答模型写作。出现来源不匹配、金额或日期错误、资料冲突等情况才追加模型复核。同一查询没有新增证据时停止重复补查。算法计算和本地检查不消耗模型额度，控制台按实际模型请求计量。
- 用 `python3 -B -m unittest discover -s tests -p 'test_research_native.py'` 验证日期对齐、估算标记、工具范围、去重及引用。上述测试不需要密钥，不调用真实模型。

### 分时任务与补采核查

1. 在控制台查看分时任务的最近检查时间与行情源时间。前者来自私有的 `asset-research/capture-health.json`，超过 90 秒未更新会提示检查。盘中同花顺成分报价按近三分钟判定，上午 09:33、下午 13:03 起检查。休市时保留最近交易日的日期。
2. 检查 `ashare-asset-research.service` 日志中的具体任务。个股、板块、访问队列与清理任务分别记录异常和恢复。单项失败不阻断下一项。访问入队使用与常规读库相同的列名访问方式。仅看到 systemd 单元运行不能确认采样正常。
3. 比对当前交易日 `asset-research/stock-batches` 下的归档文件名和 `board_source_files` 中已入库的回执。换日后旧回执分批淘汰。旧日应查分钟表与图表库，不能因当日索引中没有旧记录而推断漏采。
4. 按证券代码和交易日核对 09:31–11:30、13:01–15:00 共 240 个不同分钟。开盘标记另算。比较 `stock_history_minutes` 和 `chart_points`，并核对 `constituent_minutes` 的覆盖率及重建标记。板块成分等权估算需至少覆盖 80%，保留原始报价时点。
5. 每轮先发布最新快照，再分批淘汰旧缓存，每次最多 2,048 行。09:30–10:00、13:00–13:05 暂停这项清理。盘后回执保留每次检查时的缺口，待其后回执齐全再单列完成状态。没有多轮记录的旧文件只展示最后一次核查。如果原缺失代码均有同日账本记录，单列其后核销数。19 点使用本地正式日线核对以前交易日未销账的记录，不另发请求。

### 模型调度与收录诊断

系统凭据为采样器提供访问权限。采样器只读取用量，写入私有的 request-usage/model-plan.json。账户接口检查角色后才会返回 admin-dashboard.json 中的统计。请勿把这两个文件复制到公开目录。控制台问答在服务器内读取，答复中的数值不进入下一轮的模型上下文。

- 检查余额时先看窗口起止时间、采样时间和有效状态。过期读数不用于报告当前百分比，缺失周额度时保留空值。本站 Token 回执与账户余额分别计量。
- 看完额度曲线，再看本期各环节调用、思考档位、有效输出、耗时和未完成量。控制台的可运行时间按余额不变估算，仍受冷却、待回执、任务间隔和定时器约束。
- 对比快讯的最后查询时间、接口最新发布时间、有效条数和本轮收录数。补充频道只选政策、重大国际和行业事件，去重与筛选可能让有效返回大于零而新增为零。跨午夜补报仍归原发布日期。
- 收录后的汇总和单篇解读分开处理。汇总可先读原文，单篇失败转单独重试。公告的原文和标题依据分别计数。研报的目录、可检索页和摘要分开统计。
- 周度简报按行情、工作日材料、周末变化等分段校验。首个可复用版本需要生成分段凭证。资料、引用、提示词版本或摘要变化会使对应凭证失效。旧简报继续显示实际生成时间。
- 回滚时恢复代码和匹配的 systemd 安装副本。保留现有会话、收藏、提示词、额度采样与各业务库。重新载入单元后核对下次触发和实际回执。

## 历史新闻范围与导出

主接口限流时，历史采集暂停到冷却结束。`collection_priority_days` 中指定的日期先补采，再处理此前尝试过的日期及其拆分窗口。补采队列全部处理后才查询尚未开始的日期。连续收到限流时，按 1、2、4、8、15 分钟退避，并遵循数据源返回的更长等待时间。共享冷却拦截的调度不计入日期请求次数。看板逐秒显示冷却剩余时间。

历史标注每次发起一个 MiniMax 请求，优先处理较早日期的首标及重试条目。批量模式使用 `MiniMax-M4` 的 `low` 思考档位，每篇按独立 ID 返回结构化 JSON。解析时将证据编号还原为本篇原文并校验，无法归类的影响期限记录为 `uncertain`。批量结果的 `label.annotation_prompt` 标记为 `fulltext-sw31-impact-v2-refs+structured-batch-v4`。整批格式错误等待 2 分钟重试，两次未通过的条目逐条重试。传输超时后至少等待 5 分钟，再将重试批量减半，最少 1 篇。成功后恢复正常批量。看板显示近 10 分钟实际入库速率，点击日期可查看待首次标注、待重试和待复核条数。

范围为 **2026-05-22 00:00（含）至 2026-11-18 00:00（不含）**，180 个北京时间自然日。通过 `news`、`src=cls` 采集财联社快讯，保存接口返回的快讯正文。当返回达到 1,500 条或超过响应大小时拆分窗口。同一日期的规范化标题与正文均相同才合并正文，同标题的不同正文各自保留。原始来源记录列入 `source_occurrences`，按各自发布时间和抓取时间留存。主记录 `published_at` 取该内容最早的已观察来源时间。模型标签逐条校验证据来自本篇正文，原模型实际接受的发布时间留在 `label.input_published_at`。

| 路径 | 内容 |
| --- | --- |
| `/var/lib/ashare-radar-preview/training-news/dataset.sqlite3` | 私有原始数据、窗口队列、标注、错误和 token 计量 |
| `/var/lib/ashare-radar-preview/training-news/export/news.jsonl.gz` | 可转移至另一台机器的压缩 JSON Lines 数据 |
| `/var/lib/ashare-radar-preview/training-news/export/manifest.json` | 导出范围、条数、完成状态及压缩文件的 SHA-256 |
| `/var/lib/ashare-radar-preview/training-news/final/2026-05-22_to_2026-11-17/` | 180 天复核与全部标注完成后，定时任务自动发布通过 SHA-256 和记录数校验的正式数据与清单 |
| `/training-progress/` | 采集与标注各有月历，点击日期查看两个阶段的状态、条数和待处理明细 |

每条导出记录包括稳定 ID、来源、原始发布时间 `published_at`、实际采集时间 `received_at`、实际标注时间 `labelled_at`、标题、正文、正文散列和标注状态。标签包含文字摘要、语气、事实状态、市场及行业影响、传导方向、置信度、观察期、证据和不确定性。模型版本和提示版本随记录保留。

`backfilled=true` 的记录是在历史日期之后采集和标注。合并行情时应保留实际可得时点。做回测复现时按可得时点过滤；按发布日期做离线训练时应明确属于事后标注，并按时间划分验证集与测试集。未标注的记录保留 `label=null`。看板上的「无返回」表示源接口该窗口回空；完整性以当前数据源和已查窗口为范围。

可通过 SSH 登录后运行下列命令查看任务状态或立即生成一次导出。

```sh
systemctl list-timers 'ashare-training-*' 'ashare-cloud-research*'
journalctl -u ashare-training-news@collect.service -u ashare-training-news@label.service -n 50 --no-pager
sudo systemctl start ashare-training-news@export.service
cd /var/lib/ashare-radar-preview/training-news/export
sha256sum news.jsonl.gz
```

看板显示「正式归档已校验」后，在训练电脑上使用已有授权的 SSH 凭据下载正式清单和压缩文件。下载后比对 `manifest.json` 的 `sha256`。阶段导出仍可从 `export/` 查看。

先将 `SSH_TARGET` 设为自己的已授权 SSH 登录目标。在训练电脑上把同一批次的清单与压缩文件放在同一目录，运行 `python3 scripts/prepare_labelled_news.py <导出目录> <新目录>`。该工具校验文件散列、记录数、标注时间和原文证据，抽取已打标样本，生成 `labelled.jsonl` 和样本清单。每条记录的 `input` 是新闻输入，`output` 是 MiniMax 标签，`provenance` 保留数据可得时间与标注来源。

```sh
scp "$SSH_TARGET":/var/lib/ashare-radar-preview/training-news/final/2026-05-22_to_2026-11-17/news.jsonl.gz .
scp "$SSH_TARGET":/var/lib/ashare-radar-preview/training-news/final/2026-05-22_to_2026-11-17/manifest.json .
```

## 研报正文和阅读页

目录、正文可检索、模型摘要是三种独立状态。优先让用户查看标题和原文。研究助手按研报 ID 和具体页码引用已解析的 PDF 文字。发布端只生成主题、页码等阅读导航，正文检索库及全文留在私有状态目录。

首次安装时按下列步骤准备目录和定时器。运行环境使用项目虚拟环境、pypdf、cryptography 和支持 FTS5 trigram 的 SQLite，先检查本机模块可用性。确认能读取原有报告库，再启用任务。

~~~sh
base=/opt/ashare-radar-preview/deploy/tencent-preview
state=/var/lib/ashare-radar-preview
sudo install -d -m 0755 -o ubuntu -g ubuntu /srv/ashare-radar-preview/public/data/reports/guides
sudo install -m 0644 "$base"/ashare-research-report-index.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ashare-research-report-index.timer
systemctl list-timers --all ashare-research-report-index.timer
sudo -u ubuntu cat "$state/research-reports/index-status.json"
~~~

任务使用文件锁、45% CPU 配额和 400 MB 内存上限。盘中单批最多抓取 4 份、最多用 22 秒，盘外 18 份、88 秒，另为正文检索留出独立的时间。维护时可按服务文件中相同的用户、工作目录和环境运行 `report_page_index.py --guides-only`，只用本地资料更新导航与私有检索库。检查 `index-status.json` 中已解析、未完整和待重试的数量。不要将 `body-search-v1.sqlite3`、`reports.sqlite3`、私有页文本或会话数据放进静态目录。

## 行情详情传输与发布检查

站点使用 `ashare-preview-web.service` 的服务账号运行。特权账号直接针对线上前缀运行 `nginx -t` 可能将 `proxy` 和 `client_body` 这些私有目录改给 Nginx 的默认用户。症状是页面先收到 HTTP 200，随后大响应被截断，浏览器提示 `ERR_HTTP2_PROTOCOL_ERROR`。发布前用独立前缀测试，服务重载后再核验运行目录。配置里使用的证书和 include 路径均为绝对路径。

```sh
set -eu
conf=/opt/ashare-radar-preview/deploy/tencent-preview/nginx.conf
checkdir=$(mktemp -d)
sudo /usr/sbin/nginx -t -p "$checkdir/" -c "$conf"
# 以下按站点运行账号执行，目录权限应为 700
for leaf in proxy client_body fastcgi uwsgi scgi; do
    dir=/var/lib/ashare-radar-preview-nginx/$leaf
    stat -c '%a %U:%G %n' "$dir"
    test -w "$dir"
done
```

检查板块详情时应完整读取并解析响应，确认主图有有效坐标。银行 `801780.SI`、电子 `801080.SI` 和 PCB `885959.TI` 可作交叉样本。代理响应只用内存缓冲，超过缓冲区的部分通过流量控制发送。

## 趋势简报交付检查

控制台的趋势简报行分别显示定时器执行结果和最近交付日。进程正常结束后，若交付日落后于最近完整交易日，先看配额、冷却、内容核验或数据待齐等原因。对照 `quote-output/trends.json` 的 `expected_date`、`quote-output/trend-brief.json` 的 `trade_date` 和 `news/trend-brief-attempt.json` 的 `reason`。只有当期失败回执有效，已通过校验的同日简报优先。定时器改动需执行 `systemctl daemon-reload` 并重启 `ashare-trend-brief.timer`，再核对下一次触发时间。

## 首页分批加载

构建入口是 `python3 scripts/build_workbench.py --compress --out .cache/workbench`。主页、研报阅读页、标的和板块详情页各有独立的脚本摘要。两个详情页共用带内容哈希的 `detailstyle` 与 `detailcore`，在脚本和样式加载时并行读取第一份数据。若构建提示可选 CSP 摘要，核实脚本变动后更新 `nginx.conf` 里对应页面的摘要并重新构建。保留浏览器 PDF 获取范围和原有 CSP 约束。构建时未匹配的内联脚本使用外部文件。

1. 先部署 `request_usage.py` 等服务依赖，重启 `ashare-request-usage.service`。在状态目录的 `request-usage` 下等到 `public-market-core.json` 和 `public-market-extra.json` 都生成，逐项比对日期、版本和生成时间。组合快照 `public-market-opening.json` 继续为旧页面保留。仅看到旧文件无法确认新服务已准备就绪。
2. 先部署构建产物的 `assets/`，保留旧版哈希资源。校验 Nginx 两个站点的 internal 路径和 SSI，运行配置测试，再平滑重载。确认 `/internal/market-opening` 与 `/internal/market-extra` 对公网不可直接读取。
3. 用构建目录中的 `index.html`、`reports/index.html`、`asset/index.html` 和 `sector/index.html` 更新四个线上入口。分别核验首页两个模板中的 JSON、四个入口的脚本摘要、指数详情和板块详情的行情与历史估值，以及有效和无效研报 ID 的响应。检查有可见页码的原文链接。快照正在替换时，如版本不匹配，页面应重新读独立的摘要和日历数据。
4. 回滚时先恢复上版入口与匹配的 Nginx 配置，验证四个页面的入口，再按需回退生成服务。保留用户资料、行情历史和检索记录。

## 发布和验收

部署前先对照当前 GitHub 备份分支与云端文件。前端脚本和样式变更时更新入口页面的静态资源版本，再检查通过 SSH 转发访问的实际页面。源代码部署后仅重启受影响的长驻服务。修改单元文件后先执行 `systemctl daemon-reload`，再重启相应定时器。

```sh
systemctl is-active ashare-preview-web.service ashare-preview-relay.service
systemctl list-timers --all 'ashare-*'
curl -fsS -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8769/
journalctl -u ashare-preview-news@collect.service --since today --no-pager
```

核对快讯时分别检查采集日志的 `received`、`added_or_completed` 和公开 JSON 的 `collector.last_success_at`。收到重复内容会推进采集时间，列表只在收到新条目或更新信息时变化。盘外验证可确认服务工作和排程生效，盘中实际间隔从下一交易时段的日志核对。


### 交易所板块收盘和分时

`sector-quotes.json` 的 `price` 是最后一次盘中采样。正式日线发布后，`daily_quote` 单列同一交易日的收盘点位、前收和涨跌幅，行情列表与详情卡优先使用该字段。分时仍保留真实采样时间，包括当天最后一笔早于 15:00 或日线收盘稍有修订的情形。

`sector_minute_repair.py` 只在核心任务留出的空档取数。每个板块独立核对代码、日期、240 个分钟结束标签和至少 120 个同日采样。补回的点单列在 `relay/sector-directory.sqlite3` 的 `sector_recovery` 表，页面数据中用 `recovered_minutes` 标记。缺口不插值。跨日后、下一交易时段前，`previous_session` 保留最近一日的原日期和分时。查 `sector_checks` 可按交易日和板块检查重试与核对结果。

21 点最后一次按代码向主源补查后，若国证板块仍缺当日价格，历史采集器在空档查询国证指数官网。仅对当前目录内、当天有 15 点行情、前两天有主源日线的 98 系列深市代码生效。校验三日日期、相邻收盘和当日开高低收，成交量、成交额按前两日和当日分别核对数量级。官网尚未披露时等一小时再查，遇到限流延长至六小时。盘中实测记录原样保留，收盘单列，后续主源日线优先。

### 运行环境与跨年

- 云主机既有的 `ashare-preview-web.service.d/50-bind-privileged-ports.conf` 只为以普通用户直接监听低端口的实例存档。已有上层反向代理、监听非特权端口的部署保留基础服务的安全设置。
- 发布前运行 `python3 -B scripts/release_check.py calendar`。交易日历有效至 2027 年末，剩余 90 天会提示维护。更新时同时核对沪深、香港、美国休市和半日市、前端期望日期、三条细分指数历史窗口与年初的交易日回溯。发布后对比构建清单与实际文件的摘要。

### 盘中补采

补采只使用站内已配置的 SXData 主通道和全站限流器。每个空档最多一个请求，行情锁忙或超过入场时间就让出空档。单股当日累计分时采用[当日分钟接口](https://tushare.pro/document/2?doc_id=457)，按交易日期、代码、分钟频度、数值和交易时段过滤，保留原报价。未授权会暂停该项并给日线和估值让出后续空档。访问页面不会发起上游请求。收盘后原有[历史分钟](https://tushare.pro/document/2?doc_id=234)复核独立进行。

检查本机私有状态文件 `asset-research/spare-repair.json` 了解最近一轮结果、暂停原因、当日补齐点数。按交易日核对 `stock_history_jobs` 的完整分钟数，日线按 `cycles.sqlite3` 中的有效回执检查。上游空包不会生成分钟或把当日标记为完整。

### 每日资金动向历史

现有资金采集器保留工作日 08、16、19、20、21 时第 18 分钟的当期采集。15:10 后每三分钟和 0 至 7 时每十分钟检查最近 60 个实际交易日，每个渠道每轮最多处理一个历史交易日。没有缺口时无上游请求。沪深数据的有效分页保存在服务器私有目录，只有校对末页、沪深样本和买卖金额一致性后才发布。南向采用港交所当日记录，明确休市和缺报分开处理。两类金额保留各自币种。检查 relay/capital-flows/history-progress.json 和 quote-output/capital-flows/overview.json，不能用定时器运行次数代替补齐日期数。
