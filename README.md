# KanColle Data Parser

[![采集状态](https://github.com/Kutinana/kancolle-data-parser/actions/workflows/collect.yml/badge.svg)](https://github.com/Kutinana/kancolle-data-parser/actions/workflows/collect.yml)

从游戏主数据、官方客户端和玩家实测生成舰娘与装备数据。仓库只发布白名单字段及统计结果。运行时无需游戏账号。

**[最新版本与覆盖率](data/manifest.json) · [舰娘](data/ships.json) · [装备](data/items.json) · [待补证据](data/pending.json) · [运行记录](https://github.com/Kutinana/kancolle-data-parser/actions/workflows/collect.yml)**

## 数据如何使用

主表使用游戏 master ID 的十进制字符串作键。它和图鉴号、玩家持有舰的实例编号不同。缺失字段表示尚未确认，数字 0 有实际含义。每条记录独占一行，方便按 ID 检查 Git 差异。

| 文件 | 内容与限制 |
| --- | --- |
| [ships.json](data/ships.json) | 名称、读音、游戏舰种与舰级、面板、搭载、建造、补给、解体、强化、改造。stat.asw、los、evasion 为成长底数，对应 _max 为 Lv.99 值。speed 是基础速力 |
| [growth.json](data/growth.json) | 各形态的观测等级数、等级范围、求解状态和冲突记录。observed_since_client 为 true 表示至少有一次观测时间不早于客户端文件时间，不能证明每个等级都已经复测 |
| [pending.json](data/pending.json) | 尚缺观测、存在冲突或有多个解的项目。候选集不写入数值字段 |
| [series.json](data/series.json) | 从有实测 Lv.1 记录的形态跟踪改造路径，loop_to 标记可逆改造。base_lvl 是沿当前路径到达该形态的最低等级 |
| [remodel.json](data/remodel.json) | 以改造前 ID 为键。to 指向改造后形态。materials 是主数据的额外资源，client 是脚本明确识别到的开发资材、高速建造材及特殊消耗。保留游戏 getter 名称，未列出的特殊条件不能据此认定为零 |
| [items.json](data/items.json) | 游戏装备参数、五维类型、解体和航空队配置信息。`rarity` 原样记录 api_rare，`card.stars` 为官方卡面实际星数。hit、evasion 直接保留 api_houm、api_houk 的数值，局战等类别有特殊含义 |
| [equipment_rules.json](data/equipment_rules.json) | 舰种、单舰、增设格及星级的主数据规则。还需结合客户端格位特例才能计算最终可装备性 |
| [improvements.json](data/improvements.json) | 装备 ID → 配方 ID → 实测事实。days 按日本时间星期日 0 到星期六 6 列出二号舰 ID，0 代表二号位为空。costs 的每种消耗独立附带 seen，按二号舰 → 星期 → 实测改修星数索引。upgrades 存放实际更新后的装备 ID 和星数。lists 按「星期/二号舰」保存工厂列表首次观测、末次观测、末次上报的 Unix 毫秒值和累计次数 |
| [development.json](data/development.json) | 按公开月档汇总的开发成功数和原档哈希。首次取近期三档，后续追加新档。历史成功记录不能证明今天仍可开发 |
| [manifest.json](data/manifest.json) | 游戏版本、客户端文件时间、start2 固定提交、输入和产物 SHA-256。时间为 UTC Unix 秒。装备改修另有 [增量同步位置](data/poi_cursors.json)，单位为毫秒 |

数据使用示例可在仓库根目录直接执行。ID 980 为时津风改二。

```python
import json
from pathlib import Path

ships = json.loads(Path("data/ships.json").read_bytes())
s = ships["980"]["stat"]
for k in ("asw", "los", "evasion"):
    print(k, s.get(k), s.get(k + "_max"))
```

## 采集与证据标准

- 从[官方版本文件](https://w00g.kancolle-server.com/gadget_html5/js/kcs_const.js)读取 scriptVesion。版本文件不可用时可读取[同一文件的缓存](https://kcwiki.github.io/cache/gadget_html5/js/kcs_const.js)。从官方服务器读取对应 main.js。只做静态匹配，校验字符串表、分支、门槛和特定改造前置条件，不执行下载的 JavaScript。
- 从 [Tibowl/api_start2](https://github.com/Tibowl/api_start2/commits/master/start2.json) 取玩家保存的游戏回包，固定到具体 Git 提交。SHA-256 对 api_data 以 UTF-8、递归排序键、无多余空格编码后计算。没有使用 Wiki 编写的属性表或旧数据库补值。
- [poi 的空装采集器](https://github.com/poooi/plugin-report/blob/7d2eb062830901cbc008865a1fb8e163381a3924/src/reporters/ship-stat.ts) 检查普通格及增设格，扣除对潜强化，再[汇总上报](https://api.poi.moe/dump/ship-stat.json)。每舰每属性只用有时间戳且属于最近连续上限区间的数据。至少两个不同等级才采纳上限。旧单次异常必须有同等级更新的重复记录印证才可排除。不同等级的冲突不靠多数票解决。
- 使用玩家数据验证的成长模型 `V = B + floor((M - B) × L / 99)`。在 0 ≤ B ≤ M 内做整数区间求交，M 为游戏回包第二项。Lv.99 无法单独确定 B，Lv.100 以上继续增长。仅写唯一解。游戏直接给出的 api_tais[0] 优先。缺少显式版本号的历史记录存在时效限制。
- 装备依据 [poi 实测配方](https://github.com/poooi/poi-server/blob/0d73aa7be650043e177684520b00e62cda5cf8e9/docs/report-data.md) 和 [开发月档](https://db.poi.moe/)。只累计出现过的条件，缺样本不代表不可能。没有从出击装备猜初装，也没有根据基础速力或同级舰猜 speed_rule。

## 自动运行

[GitHub Actions](.github/workflows/collect.yml) 在每小时第 17、47 分探测版本、主数据修订与属性快照。版本领先主数据时等待后续采集，防止把两次维护的数据拼在一起。游戏版本不变，玩家属性快照更新也会重算。每天 17:37 UTC 单独追赶装备改修和开发记录。定时执行可能排队，实际时间以 Actions 为准。

代码推送到 main 会执行测试和在线刷新。手动运行可在 Actions 选 all、game 或 equipment。PR 只跑离线验证。工作流仅在文件内容变化时提交指定的数据文件，普通推送遇到并发冲突会停止。客户端结构变化、主表缺行、已知数值无故丢失等情况会让任务失败，已有公开快照仍然保留。

## kcwiki 更新报告

打开 [kcwiki review](https://github.com/Kutinana/kancolle-data-parser/actions/workflows/kcwiki.yml) 手动发起，或在 [Collect game data](https://github.com/Kutinana/kancolle-data-parser/actions/workflows/collect.yml) 的采集运行页查看自动报告。定时采集仅在发布了数据变化时生成新报告。推送到 main 的程序改动也会跑一次，纯文档和 data 目录的推送除外。报告任务使用本次采集实际发布的提交。

在 Actions 运行摘要中下载 **kcwiki-review**，解压后打开 `index.html`。可以按模块、编号、舰名、字段或依据搜索。`updated/` 只放有差异且通过冲突检查的完整 Lua 模块。`diff/` 以本次复核时的线上原文为起点。未能确定的字段保留现值，按原因列在 `pending.tsv`。新增的一手核验明细 `verified.tsv` 也列出原值吻合项，基线核验结果与最终三方合并分开统计。历史冲突在新候选里再次出现的部分见 `priority.tsv`。上批回放在 `replay/`，不用于本次提交。

装备采用数量按相对线上修订的装备编号去重。生成新批次时，若有上批回放且装备线上原文一致，`equipment.tsv` 还按装备编号、字段、线上值和合并值标明上批已有、新增或值有变化。在 HTML 选择「采用」和「舰娘装备数据改」可以筛选本次新增或有变化的字段。没有可比回放的批次显示未对照。

**卡面星数仅供参考。** 既有装备的稀有度沿用线上原文，旧批次的复核与回放也适用。HTML 的「卡面星数」和 `stars.tsv` 单列当前线上与卡面不一致的装备、图片链接和核验依据。这些差异不计入采用、冲突、默认 Lua 或差异文件。全新条目可以用已经核实的卡面星数初始化。深海装备的数值型稀有度和改修等级仍按各自的规则处理。

在 **Run workflow** 选择 main 和运行模式。

| 模式 | 行为 |
| --- | --- |
| `check` | 提交前复核。原始基线 A 和候选 B 保持不变，只重新取得最新线上修订 C。留空时取最近一次成功生成的新批次，也可以填写该批次摘要中的数字运行 ID，即 Actions 链接中 `runs/` 后面的数字 |
| `fresh` | 直接使用 main 已采集的数据和最新 kcwiki 生成新批次。运行 ID 留空。需要先更新游戏数据时，在 Collect game data 里选择 all |

程序只向 kcwiki 发出匿名查询。没有登录、获取编辑令牌或提交页面的步骤。报告任务只有 GitHub 内容和 Actions 的读取权限。采集任务仍只提交 data 文件白名单。

### 合并与证据

- 只有程序改时采用 B，只有线上改时保留 C，双方结果相同无需重复编辑。同一字段出现不同值、删除与修改碰撞、关联字段冲突时沿用 C，整份模块暂不打包。若复核期间页面再次变化，暂缓全部 Lua。手动提交前请确认页面修订号与报告一致。
- 游戏主表的直接参数优先。无前驱且有 Lv.1 实测的起点和唯一前驱的非起点可纠正改造前。多前驱或可回到初始形态的记录列入 `protected.tsv`。成长下界须有唯一解，只有旧版观测的差异保留待核。
- 用游戏客户端的 SlotLoader 路径读取 390 × 390 装备卡。按左下红带金色图形的数量、位置、大小和填充比例核对星数，不用 api_rare 算星数。卡面文件、版本、装备身份和稀有度相同则复用记录。首次核对共 585 张，581 张能直接识别。110、388、389、504 的图案与星重叠，人工读图结果仅绑定到该 ID 和原图 SHA-256。只发布星数和校验信息，未知版式暂缓。敌装备模块使用数值型 api_rare，零稀有度与未确认的零战斗参数分开处理。
- 工厂改修按目标、星级覆盖及消耗一致性判断。只有实测更新或部分星级时，列出二号舰、材料和价格，保留没有完整消耗阶段的原表。可开发性仅有过往月档时保留原值。
- 改修星期依据 [poi 上报器](https://github.com/poooi/plugin-report/blob/7d2eb062830901cbc008865a1fb8e163381a3924/src/reporters/remodel-recipe.ts) 的游戏工厂列表和明细。原有双重证据路径核对同一装备、配方、星期、二号舰的近 14 天开放和普通消耗，并验证多星级。新增规则只补 × 或 ?，按日本时间检查列表首末观测，末次上报在 14 天内，末次观测避开换日前后三分钟，时钟偏差不超过三分钟。至少两次观测，首末相隔一小时以上或另有近期同日普通消耗。只补确切观测形态。已有二号舰名单里的系列简称保持不动。当天原名单未列出的系列若有多个形态各自通过核验，则一并列出。累计次数不等于独立玩家数。
- 二号舰 ID 0 表示空位。填 〇 要求空位近期有列表与明细、累计至少两个普通星级，同一条件有至少 30 个二号位编号及至少三个舰种的实际双重正例。其含义是无需指定二号舰，未逐艘穷举。时间窗以各主题的采集游标为准。只保留按配方汇总的事实。
- [敌方实装样本](review/enemy_slots.json) 来自 KCNav 玩家战斗回包及编成汇总，记录了请求地址、时期、样本数和敌方装备数组。比对游戏 ID、名称、历史装备编号及全序列。末格有实装可以确认应保留的格数下限，空位不能证明最大格数。样本不证明搭载量，也不推算未观测装备。
- ShipClass 复用已存在且唯一映射的 api_ctype 显示组。同一类别分多个子组时保留无法归类的原值。装备格名称能与官方原名核对时保留原文。装备的重复备注或重复无数量列仍列为疑点，整行保留，唯一可读的星数可供单独核对。
- 静态提取逐格例外，核对装备选择方法的结构。没有对应版本的官方客户端或选择代码发生不认识的变化时，暂缓装备适用与装备格，其余模块继续。不会执行游戏脚本或下载的 Lua。
- **kcwiki-state** 是供程序复核的快照，包含公开模块基线、原候选及证据摘要。它和报告均保留 30 天。复核只从本仓库 main 成功运行的受信工作流恢复状态，校验压缩包摘要、允许的文件名与内容哈希。过期后请生成新批次。复核本身没有创建新基线。
- 阅读 HTML、TSV 和 JSON 时请区分按字段统计的变更和按装备 ID 展开的增设许可。候选 Lua 沿用 [kcwiki](https://zh.kcwiki.cn/) 原文，模块来源和具体修订链接见报告。

本地也可使用同一份代码。以下命令使用仓库根目录中的 data 文件和公开网络源，输出目录须为新目录。

```sh
python -m review fresh --revision "$(git rev-parse HEAD)" --out local/batch1
python -m review check --previous local/batch1/state --out local/check1
```

## 本地运行

使用 Python 3.11 或以上版本，仅依赖标准库。在仓库根目录执行。

```sh
python -m unittest discover -s tests -v
python -m collector verify
python -m collector poll
python -m collector refresh
python -m collector equipment
python -m collector export
```

poll 在输入没有变化时略过大文件。refresh 跳过该优化。equipment 按上次时间戳回读边界并去重。export 把当前公开数据转为 local/ 下两个 WhoCallsTheFleet 风格的 NeDB 文件，补入实测开发、改修、装备更新正例。只涵盖有可靠依据的字段，保留游戏分类编号，不代填第三方图鉴的私有分类、译名和编辑资料。

要核对个人抓取的主数据，将 start2.json、同版本原始 main.js 和 poi 的 ship-stat.jsonl 放到 inputs/，运行 `python -m collector offline`。输出只写 local/data/。start2 支持 api_data 包装和 svdata= 前缀。不要提交个人回包、账号、Cookie、令牌、HAR 或游戏脚本。
