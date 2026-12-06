# 外置复测包 · retest-pack

台架复测只够跑很少几次。本包用 **3 次运行 × 6 个时间戳**，把"末端余量相同"的异常归因到三种解释之一：**出口速率**、**上游传播**、**门窗等待**。

本包独立放置，不修改仓库现有应用与内置样例：`scenarios/v0-baseline.json` 与内置样例 `coupled`（错位门窗）内容逐字节等价，可直接对照；两个变体在其上各动两个有联动关系的旋钮。所有期望读数均通过仓库回放入口（`/api/replay`、`/api/trace`、`/api/compare`）实采，原样响应存于 `expected/`。

## 包内容

| 文件 | 作用 |
| --- | --- |
| `scenarios/v0-baseline.json` | 基准场景（= 内置样例 `coupled`） |
| `scenarios/v1-rate-shift.json` | 受控变体 V1：出口速率换挡，门窗错位补偿 |
| `scenarios/v2-prop-shift.json` | 受控变体 V2：上游传播归零，门窗错位补偿 |
| `expected/trace-*.json` | 三次运行中 `clock:1` 的 `/api/trace` 原样响应 |
| `expected/compare-v0-v1.json`、`compare-v0-v2.json` | 仓库对照入口的原样响应 |
| `expected/summary.json` | 三次运行的计数与 `clock:1` 逐跳事实汇总 |
| `field-sheet.csv` | 现场录入表：39 行 = 3 运行 ×（6 原始读数 + 7 推算分量），期望值已预填 |
| `ORDER.md` | 一页复测顺序，现场按此执行 |

## 判别依据（模型算术）

目标帧 `clock:1`：类别 7，100 字节，路径 `inlet → outlet`，释放 0 µs，相对期限 28 µs。

- 线速发帧时长 `serialize = ceil(bytes × 8 / rate_mbps)`
- 到达 `arrival = send_end + propagation`（传播从最后一位发出起算）
- 门窗等待 `gate_wait = send_start − enqueue`（本包三次运行中 `clock:1` 入队时 `line_free_at == enqueue` 且队首即本帧，等待全部来自门表，无占线/排队成分）
- 末端余量 `slack = deadline − arrival`

## 三个受控变体

| 运行 | 场景文件 | 相对基准的改动 |
| --- | --- | --- |
| r1 · V0 | `v0-baseline.json` | 无（内置 `coupled` 原样） |
| r2 · V1 | `v1-rate-shift.json` | `outlet` 线速 100→200 Mb/s（发帧 8→4 µs）；`outlet` 门表相位 8→14（窗晚开 6 µs） |
| r3 · V2 | `v2-prop-shift.json` | `inlet` 传播 2→0 µs；`outlet` 门表相位 8→10（窗晚开 2 µs） |

## 末端余量相同、逐跳事实不同（实采）

`clock:1` 逐跳事实（µs），三次运行 **slack 全为 +6**：

| 读数 | V0 | V1 | V2 |
| --- | --- | --- | --- |
| inlet 发帧开始 / 结束 | 0 / 8 | 0 / 8 | 0 / 8 |
| outlet 入队 | 10 | 10 | **8** |
| outlet 门窗等待 | 0 | **4** | **2** |
| outlet 发帧开始 / 结束 | 10 / 18 | **14** / 18 | 10 / 18 |
| 终点到达 | 22 | 22 | 22 |
| 末端余量 | +6 | +6 | +6 |

由此得到两个（实为三个）等余量对偶：

- **对偶 A（V0↔V1）· 出口速率 vs 门窗等待**：入队、发帧结束、到达全同，唯一差别是 outlet 发帧开始（10 vs 14）。V1 用更快的线速（4 µs）换回更晚的窗（等待 4 µs）。
- **对偶 B（V0↔V2）· 上游传播 vs 门窗等待**：outlet 发帧区间与到达全同，唯一差别是 outlet 入队时刻（10 vs 8）。V2 少了 2 µs 上游传播，被门窗等待 2 µs 吃回去。
- **对偶 C（V1↔V2）· 出口速率 vs 上游传播**：到达相同，入队与发帧开始均不同，需两个读数同时区分。

仓库对照入口的实证：`POST /api/compare` 对 V0↔V1、V0↔V2 均报告 `clock:1` 的 `slack_delta = 0` 且 `changed = false`（见 `expected/compare-*.json`）。**帧级结果完全重合，差异只存在于逐跳事件**——这就是必须到台架采逐跳时间戳、而不能只看末端余量的原因。

## 关键读数：删掉任一个为什么就不能区分

三次运行的原始读数元组 `(inlet.start, inlet.end, outlet.enqueue, outlet.start, outlet.end, arrival)`：

```
V0 = (0, 8, 10, 10, 18, 22)
V1 = (0, 8, 10, 14, 18, 22)
V2 = (0, 8,  8, 10, 18, 22)
```

| 缺失读数 | 直接后果（在本包变体与观测点内） | 重新不可区分的解释 |
| --- | --- | --- |
| `outlet.enqueue` | V0 与 V2 元组完全重合 | 上游传播 vs 门窗等待 |
| `outlet.send_start` | V0 与 V1 元组完全重合 | 出口速率 vs 门窗等待 |
| `outlet.send_end` | `serialize_out` 与 `prop_out` 不可算；V1 的（开始 14、到达 22）同时兼容（时长 4 + 传播 4）与（时长 8 + 传播 0） | 出口速率 vs 末跳传播 |
| `inlet.send_end` | `prop_in = outlet.enqueue − inlet.send_end` 不可算；入队移动无法归因 | 上游传播 vs 上游发送时刻（上游门窗/占线） |
| `arrival` | `slack` 不可算，"余量相同"这一前提本身不成立 | 全部对偶 |
| `inlet.send_start`（建议） | 本包三运行中恒为 0，不参与变体区分；但入口段门窗等待将无读数可检 | 入口段门窗等待（漏检） |

V1 与 V2 之间删掉任一单读数仍可区分（另一项不同），但 V0↔V1、V0↔V2 各自由**唯一一个读数**支撑判别——三次运行、六个读数即最小完备集，没有冗余。

## 现场必须采集的时间戳

对每次运行、目标帧 `clock:1` 采集 6 个原始时间戳（`field-sheet.csv` 中 `kind=raw` 行，`necessity` 与缺失后果已逐行标注）：

1. `inlet` 发帧开始（建议）
2. `inlet` 发帧结束（关键）
3. `outlet` 入队（关键，对偶 B 唯一判别读数）
4. `outlet` 发帧开始（关键，对偶 A 唯一判别读数）
5. `outlet` 发帧结束（关键）
6. 终点到达（关键）

释放时刻（0 µs）与期限（28 µs）由配置已知，无需测量。推算分量（`kind=derived` 行）由原始读数算出，用于对照期望列。

## 可追溯性约定

每行读数按 `run → scenario 文件 → frame(clock:1) → egress(inlet/outlet) → reading` 定位；`expected/trace-*.json` 是 `/api/trace` 的原样响应，可与台架实测逐字段对照。三次运行的其余帧时序在变体间会移动（见 `expected/summary.json` 的 `totals`），不影响 `clock:1` 的逐跳事实。

## 边界

上述"删掉即不可区分"的结论仅在本包三个变体与所列观测点内成立；它保证的是：在这三个场景的读数空间里，六个读数无一冗余。现场复跑步骤见 `ORDER.md`。
