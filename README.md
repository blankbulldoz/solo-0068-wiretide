# 帧汐 · Wiretide

帧汐是一座离线使用的以太网出口门控验算台。它接收固定转发路径、周期门表和帧计划，回放非抢占式存储转发，给出逐帧送达、队列丢弃以及期限余量。工程规则见 [PROJECT_SPEC.md](PROJECT_SPEC.md)。

## 启动

使用 Python 3.10 或更新版本。Python 服务与网页均无第三方依赖。

```bash
python3 -m compileall -q wiretide
python3 -m wiretide --port 8768
```

浏览器打开 `http://127.0.0.1:8768/`。选择错位门窗、分支合流或周期边界场景，也可导入 `examples/` 中的 JSON。修改输入后点击运行。帧轨迹可以复核每一跳，总览显示当前回放范围内的物理出口占用。编辑文本需要再次运行才会更新这些结果。

对照时先完成一次回放并设为基准，再运行修改后的输入。封存当前回放后可下载交接件，使用“核验交接件”上传；文件默认写入 `.wiretide-archive/`，可用 `--archive` 改目录。输入和归档均在本地处理。

## 输入与接口

场景包含 `title`、`horizon`、`ports`、`streams`。每个出口声明源节点、目标节点、速率、传播时间、队列字节容量及门表。门表由 `phase` 与 `slots` 组成，并可用可选的 `continuous` 列表声明走“连续开门”口径的类别。开放类别采用 0–7，较大的类别优先。同类按入队顺序处理。同刻入队按流标识、帧序号排序。流声明固定路径、线上字节数、相对期限及释放时间数组，或由 `first`、`period`、`count` 构成的周期计划。时间单位为 µs。回放范围不超过 2,000,000 µs，展开最多 320 帧，并受总工作量预算约束。

### 单条目与连续开门两种口径

- 缺省（旧场景）仍是**单条目口径**：当前条目必须完整容纳整帧，即使下一条目也开着同一类别，行为与历史完全一致。
- 列入门表 `continuous` 的类别改用**连续开门口径**：同类连续开着的相邻物理条目合并为一个实际可发区间，发送可跨条目、跨周期接缝（周期末尾接到下一周期）。保护带只挂在该类真正关门前的最后一个开放条目上，内部条目的保护带不截断连续发送。
- 某类在全部 12 个条目都开着时为整轮常开：本轮与下一轮都不存在关门边界，区间标记为 `always-open`、无 `usable_until`，任意时刻都可起帧。
- `/api/gate` 可带可选 `class` 与 `duration`，同时返回**物理条目**（半开区间、单条目 `usable_until`）与该类的**实际可发区间**（合并条目、保护带位置、资格原因）。资格原因区分 `eligible`、`span-cross`（跨界可发）、`span-guard`（保护带前需等待）、`always-open`、`closed`、`no-fitting-window`。恰好发至保护带起点成立，再多占 1 µs 即判等待下一开放段。

| 接口 | 请求及结果 |
| --- | --- |
| `GET /api/samples`、`GET /api/sample/{name}` | 列出或读取示例输入 |
| `POST /api/replay` | 完整场景 → 出口说明、帧状态、事件与计数 |
| `POST /api/trace` | `{scenario, frame}` → 单帧逐跳及事件 |
| `POST /api/ports` | `{scenario, port}` → 占用和端口事件 |
| `POST /api/gate` | `{scenario, port, time}` → 该时刻所在的半开门窗 |
| `POST /api/compare` | `{base, candidate}` → 按帧对照两次回放 |
| `POST /api/seal`、`GET /api/archive/{checksum}` | 提交场景封存与获取交接件 |
| `POST /api/verify` | 交接件 → 摘要与独立复算结论 |

```bash
curl -sS -H 'Content-Type: application/json' --data-binary @examples/coupled.json \
  http://127.0.0.1:8768/api/replay
```

## 运行核验

自动化测试套件暂缓。`.project-runtime.json` 列出各工作流的有界线上合同检查，每项通过临时环回实例访问真实入口，文件操作使用临时目录。

```bash
python3 -m wiretide.inspection contention
python3 -m wiretide.inspection verify
python3 -m wiretide.inspection continuous
```

## 连续开门工具（`tools/`）

门表生成与双版本核对脚本只依赖标准库，均以隔离模式 `python3 -I` 运行：

| 脚本 | 作用 |
| --- | --- |
| `gate_generator.py` | 生成 8 类、每周期 12 条目的门表：类别 3 整轮常开、类别 5 仅在周期接缝处连续（每轮内部仍关门）、类别 7 单条目对照 |
| `version_builder.py` | 从同一物理门表派生封存旧版（去掉 `continuous`，单条目口径）与新版（连续口径） |
| `adaptation_benchmark.py` | 两版各跑 5000 个帧适配查询并核对 1 秒预算、保护带起点与多占 1 µs、切换首条读数 |
| `invariant_check.py` | 断言接缝跨界、保护带归属、常开跨两轮无关门边界、负时刻等不变量 |
| `http_crosstalk_check.py` | 经真实 HTTP 服务交替查询两版，验证各自重现、无串版，并复算封存旧版 |
| `replay_check.py` | 两版端到端回放并封存旧版交接件到 `tools/archive/` |
| `preview_watch.py` | 每秒监视门表相关文件，编辑后重建两版并在 1 秒内返回 5000 查询预览（`--once` 单跑） |
