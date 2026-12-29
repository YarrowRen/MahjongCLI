# 对局引擎开发交接

## 默认规则 ranked-v1

下表记录本项目当前的裁定，供修改规则或导入外部牌谱时核对。规则配置入口为 `GameConfig` 和 `RuleSet`，终端菜单使用默认值。表中部分行为由引擎固定实现。

| 项目 | 四麻 | 三麻 |
| --- | --- | --- |
| 牌与赤五 | 136 张，万筒索各一赤 | 108 张，去二至八万，筒索各一赤 |
| 起点 / 终局目标 | 25,000 / 30,000 | 35,000 / 40,000 |
| 副露 | 可吃碰杠，禁止食替，允许食断 | 不可吃，可碰杠，禁止食替，允许食断 |
| 立直后暗杠 | 仅限刚摸到第四张，摸前与杠后待牌集合相同 | 同四麻 |
| 抢杠与拔北 | 可抢加杠，不开放暗杠荣和 | 同四麻，另允许荣和拔出的北，拔北本身不提供抢杠役 |
| 补牌 | 杠最多四次 | 杠最多四次，与拔北共用八次补牌，立直后只可拔刚摸的北 |
| 荣和与本场 | 双响时近家收供托与本场，每本场 300 点，三响流局 | 双响同四麻，每本场 200 点 |
| 自摸 | 每家另付每本场 100 点 | 自摸损，只有两家支付，每家另付每本场 100 点 |
| 役满与包牌 | 复合役满累加，累计役满封顶一倍。大三元、大四喜包牌，自摸责任者全付，荣和分摊且责任者付本场 | 同四麻 |
| 荒牌 | 不听罚符共 3,000 点，流局满贯替代罚符 | 同四麻，罚符共 2,000 点 |
| 途中流局 | 九种九牌、四风连打、四家立直、多人四杠、三响 | 九种九牌、多人四杠 |
| 终局 | 负分结束，零分继续。同分按起始座次，末庄达标且第一可和了止、听牌止。无人达标最多延长一场风 | 同四麻，每个场风三局，连庄另计 |

## 创建一场对局

以下示例在仓库根目录运行，无需终端渲染。三麻、四麻分别由 `is_sanma=True` 和默认值选择。也可只传 `num_players=3`，显式矛盾的人数与模式会被拒绝。

```python
from mahjong.engine.event import EventBus
from mahjong.engine.game import GameConfig, GameState
from mahjong.engine.round import run_round
from mahjong.player.base import build_game_view
from mahjong.player.greedy_ai import GreedyAI
from mahjong.rules.profile import RuleSet

config = GameConfig(is_sanma=True, is_tonpuu=True, rules=RuleSet())
names = ["A", "B", "C"]
players = [GreedyAI(name) for name in names]
game = GameState(config, names, EventBus())

while not game.is_finished:
    rs = game.setup_round()

    def decide(seat, options):
        view = build_game_view(
            seat, rs.players, rs.round_wind, rs.honba, rs.riichi_sticks,
            rs.wall.remaining, rs.wall.dora_indicators,
            last_discard=rs.last_discard, last_discard_player=rs.last_discard_player,
            response_kind=rs.response_kind,
        )
        return players[seat].choose_action(view, options)

    game.advance_round(run_round(rs, decide))

print(game.final_scores)
```

## 代码边界

- `engine/game.py` 管理一场对局。`setup_round` 复用座位对象并重置每局状态。保存历史时记录 ID、分数和结果，避免保留可变的玩家对象。
- `engine/turns.py` 是实战与 XML 回放共用入口。保留 `mahjong.engine.round.run_round` 导入路径。默认执行发牌，牌谱已有起手牌时可传 `deal=False`。
- `engine/moves.py` 生成选择。`engine/action_validator.py` 在调用策略之前保存独立合法候选，返回值须匹配当前座位、阶段和牌。校验失败抛出 ValueError。直接调用 RoundState 的 process 方法属于底层操作，调用方负责满足前置条件。
- `player/base.py` 给策略提供独立的手牌副本与公开信息，牌与面子为不可变值。策略可在自己的副本上试算。事件总线包含完整牌山，只用于可信的日志和终端订阅者。
- `rules/scoring.py` 计算单手价值。`engine/settlement.py` 决定各座位收付，处理复合役满、包牌、双响、本场、供托和荒牌支付。`engine/progression.py` 用刚结束一局的庄位、分数和结果判断终局。
- `rules/profile.py` 提供不可变的运行参数。通过构造 `RuleSet` 可以调整食替、杠宝牌时机、流局满贯、责任支付、四杠散了、延长与末庄止，以及三麻和四麻的不听罚符总额。自定义配置宜另取 name，便于核对日志。默认值参考[天凤段位规则](https://tenhou.net/man/)，不承诺兼容所有赛事和地方变体。

## 三个容易误用的时间点

1. 立直宣言先触发 RIICHI_DECLARE，再打牌。响应窗口关闭且未被荣和才会触发 RIICHI_ACCEPTED。只有此时才扣除 1,000 点，增加立直棒。宣言牌被鸣仍成立，但一发取消。
2. 杠与拔北共用补牌队列。正常四麻发牌后活牌 70 张，三麻 55 张。补牌时从活牌尾部补入王牌。翻指示牌不再重复扣减活牌。加杠与拔北先给他家荣和机会，放过后写入振听。默认暗杠即翻，明杠延迟到打牌或下一次杠前。四杠散了先处理岭上和及随后舍牌的荣和。
3. 玩家分数在受理立直时已减少。`RoundResult.score_changes` 表示仍需结算的支付，`net_changes` 表示本局从开始到结算的净变化。只调用一次 `game.advance_round(result)`。流局供托带至下一局，整场结束若仍有剩余供托则给第一名。终局最终值读取 `game.final_scores`。

## 回放与验证

日志 v2 存储完整牌山、实体牌 ID、起始分、规则、本场、供托、鸣牌来源、和牌张、支付与净值。回放的 step 0 为发牌后，最后一步显示结算面板。回放玩家分数为动作阶段的分数，面板另列本局净变化。旧日志缺少实体 ID 或翻牌时点时只能按原始动作近似还原。切换日志路径须在启动前设置环境变量。

```bash
python -m pytest tests/test_review.py tests/test_engine_contracts.py -q
python -m pytest tests/test_invariants.py tests/test_replay.py -q
python -m pytest tests/tenhou_replay/test_synthetic.py -q
TENHOU_XML_DIR=/path/to/xml python -m pytest tests/tenhou_replay/ -v
```

合成 XML 覆盖立直宣言牌放铳、九种九牌、跨局本场与拔北补摸等路径，并包含错误番符和支付的反例。外部测试支持可合法使用的 XML、XML.GZ、MJLOG 及单独的 ZIP 语料流程，详见[真实牌谱回归测试](CORPUS-CN.md)，建议选取与配置一致的有赤、允许食断的段位战。驱动由记录重建已知牌序，未出现的牌位只能补齐。副露去重后，等价的非赤实体牌可按牌种匹配。役种编号参照 [mjlog 格式资料](https://github.com/tayayan/mahjong-analyzer/blob/master/docs/tenhou_mjlog.md)。若有 owari，最后一局校验终局条件和各家原点。没有外部数据时，测试结果不可外推到真实牌谱全量一致率。
