# 复测顺序（一页）

**目的**：3 次运行，对目标帧 `clock:1`（期限 28 µs，期望余量 +6 µs）采 6 个时间戳，判定异常来自**出口速率**、**上游传播**还是**门窗等待**。

## 0. 准备（仓库根目录，一次性）

```bash
python3 -m compileall -q wiretide
python3 -m wiretide --port 8768
```

## 1. 三次运行（顺序执行，每次只做一帧的读数）

| 步骤 | 场景文件 | 采数对象 |
| --- | --- | --- |
| r1 | `retest-pack/scenarios/v0-baseline.json`（等同内置样例 coupled） | `clock:1` |
| r2 | `retest-pack/scenarios/v1-rate-shift.json` | `clock:1` |
| r3 | `retest-pack/scenarios/v2-prop-shift.json` | `clock:1` |

每次运行记录 6 个时间戳到 `field-sheet.csv` 对应 `run` 行的 `measured_us` 列：

1. `inlet` 发帧开始 → 2. `inlet` 发帧结束 → 3. `outlet` 入队 → 4. `outlet` 发帧开始 → 5. `outlet` 发帧结束 → 6. 终点到达

网页操作：导入场景 JSON → 运行 → 帧轨迹选 `clock:1` → 逐跳读出上述时刻。命令行等价：

```bash
# 回放（三次，各换一个场景文件）
curl -sS -H 'Content-Type: application/json' --data-binary @retest-pack/scenarios/v0-baseline.json \
  http://127.0.0.1:8768/api/replay
# 单帧逐跳（body 需嵌入场景，用 python 组包）
python3 -c "import json;s=json.load(open('retest-pack/scenarios/v0-baseline.json'));print(json.dumps({'scenario':s,'frame':'clock:1'}))" \
  | curl -sS -H 'Content-Type: application/json' --data-binary @- http://127.0.0.1:8768/api/trace
```

## 2. 期望读数速查（µs，实测应逐格核对）

| 读数 | r1(V0) | r2(V1) | r3(V2) |
| --- | --- | --- | --- |
| inlet 发帧开始 | 0 | 0 | 0 |
| inlet 发帧结束 | 8 | 8 | 8 |
| outlet 入队 | 10 | 10 | **8** |
| outlet 发帧开始 | 10 | **14** | 10 |
| outlet 发帧结束 | 18 | 18 | 18 |
| 终点到达 | 22 | 22 | 22 |
| 末端余量 | +6 | +6 | +6 |

## 3. 判定（用 CSV 的 derived 行算分量，与期望列比对）

- `serialize_out = 发帧结束 − 发帧开始` ≠ `ceil(800 ÷ 线速)` → **出口速率**
- `prop_in = outlet入队 − inlet发帧结束` ≠ 配置传播 → **上游传播**
- `gate_wait = outlet发帧开始 − outlet入队` ≠ 0（入队时线空）→ **门窗等待**
- 三项均符合期望而到达仍漂移 → 查 `prop_out = 到达 − outlet发帧结束`（末跳传播）

## 4. 关键读数警示（漏采即前功尽弃）

- 缺 **outlet 入队** → r1 与 r3 重合：上游传播 vs 门窗等待不可分
- 缺 **outlet 发帧开始** → r1 与 r2 重合：出口速率 vs 门窗等待不可分
- 缺 **outlet 发帧结束** → 出口速率 vs 末跳传播不可分
- 缺 **inlet 发帧结束** → 上游传播 vs 上游发送时刻不可分
- 缺 **到达** → 余量不可算，全部对偶重合

## 5. 复核与封存（可选）

```bash
# 对照：仓库入口确认 clock:1 余量差为 0（帧级不可分，差异在逐跳）
python3 -c "import json;a=json.load(open('retest-pack/scenarios/v0-baseline.json'));b=json.load(open('retest-pack/scenarios/v1-rate-shift.json'));print(json.dumps({'base':a,'candidate':b}))" \
  | curl -sS -H 'Content-Type: application/json' --data-binary @- http://127.0.0.1:8768/api/compare
# 封存与核验
curl -sS -H 'Content-Type: application/json' --data-binary @retest-pack/scenarios/v0-baseline.json \
  http://127.0.0.1:8768/api/seal
```

原理与必要性证明见 `README.md`；期望证据原样响应在 `expected/`。
