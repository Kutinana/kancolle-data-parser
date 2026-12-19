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
| [items.json](data/items.json) | 游戏装备参数、五维类型、稀有、解体和航空队配置信息。hit、evasion 直接保留 api_houm、api_houk 的数值，局战等类别有特殊含义 |
| [equipment_rules.json](data/equipment_rules.json) | 舰种、单舰、增设格及星级的主数据规则。还需结合客户端格位特例才能计算最终可装备性 |
| [improvements.json](data/improvements.json) | 装备 ID → 配方 ID → 实测事实。days 按日本时间星期日 0 到星期六 6 列出二号舰 ID，0 代表二号位为空。costs 的每种消耗独立附带 seen，按二号舰 → 星期 → 实测改修星数索引。upgrades 存放实际更新后的装备 ID 和星数 |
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
