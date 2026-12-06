# 帧汐 · Wiretide

帧汐是一座离线使用的以太网出口门控验算台。它接收固定转发路径、周期门表和帧计划，回放非抢占式存储转发，给出逐帧送达、队列丢弃以及期限余量。工程规则见 [PROJECT_SPEC.md](PROJECT_SPEC.md)。

## 启动

使用 Python 3.10 或更新版本。Python 服务与网页均无第三方依赖。

```bash
python3 -m compileall -q wiretide
python3 -m wiretide --port 8768
```

浏览器打开 `http://127.0.0.1:8768/`。选择错位门窗、分支合流、周期边界场景，或导入 `examples/` 中的 JSON；信用整形复测另提供 `credit-coupled`（从 coupled 派生的归零双落点）、`credit-monitor`（1.8 秒静默后三类突发）与 `credit-beat`（短对照逐拍）三个内置样例。修改输入后点击运行。帧轨迹可以复核每一跳，总览显示当前回放范围内的物理出口占用。编辑文本需要再次运行才会更新这些结果。

## 可选信用整形

某个出口的队列可加可选 `credit` 块（不写则与旧模型完全一致）：

```json
{ "class": 4, "bytes": 250,
  "credit": { "gain": 3, "debit": 6, "lower": -2000, "upper": 2000 } }
```

`gain` 为等待且本类门开时的整数累计率（信用单位/µs），`debit` 为发送期间的扣减率，`lower/upper` 为包住零的上下限，初始信用为 0。关门且未在发时冻结并记录停顿起止；空闲队列正信用归零，负债只在开门时向零恢复。队首开传须同时满足信用非负、线空闲、整帧能放进当前门窗（含保护带）。回放结果新增 `kind:"credit"` 事件（归零行保留 t−1/t 两侧数值）与 `credit` 流水；`/api/ports` 与浏览器“占用明细”会显示这些行。

边界复测材料、一键再生脚本与锚点说明见 [`credit-replay/README.md`](credit-replay/README.md)：

```bash
bash credit-replay/run.sh
python3 -m wiretide.credit_report examples/credit-monitor.json \
  --out credit-replay/reports --name credit-monitor --time-limit 2
```

单次完整回放+报告在普通机器上为毫秒级，2 秒合同由生成器与 `wiretide.inspection credit` 断言。

对照时先完成一次回放并设为基准，再运行修改后的输入。封存当前回放后可下载交接件，使用“核验交接件”上传；文件默认写入 `.wiretide-archive/`，可用 `--archive` 改目录。输入和归档均在本地处理。

## 输入与接口

场景包含 `title`、`horizon`、`ports`、`streams`。每个出口声明源节点、目标节点、速率、传播时间、队列字节容量及门表。门表由 `phase` 与 `slots` 组成。开放类别采用 0–7，较大的类别优先。同类按入队顺序处理。同刻入队按流标识、帧序号排序。流声明固定路径、线上字节数、相对期限及释放时间数组，或由 `first`、`period`、`count` 构成的周期计划。时间单位为 µs。回放范围不超过 2,000,000 µs，展开最多 320 帧，并受总工作量预算约束。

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
python3 -m wiretide.inspection credit   # 信用双落点/1.8s 监控/逐拍对照 + 2s 时限 + 信用场景封存复算
```
