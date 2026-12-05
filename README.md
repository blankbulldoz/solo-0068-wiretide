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

场景包含 `title`、`horizon`、`ports`、`streams`。每个出口声明源节点、目标节点、速率、传播时间、队列字节容量及门表。门表由 `phase` 与 `slots` 组成。开放类别采用 0–7，较大的类别优先。同类按入队顺序处理。同刻入队按流标识、帧序号排序。流声明固定路径、线上字节数、相对期限及释放时间数组，或由 `first`、`period`、`count` 构成的周期计划。时间单位为 µs。回放范围不超过 2,000,000 µs，展开最多 320 帧，并受总工作量预算约束。

| 接口 | 请求及结果 |
| --- | --- |
| `GET /api/samples`、`GET /api/sample/{name}` | 列出或读取示例输入 |
| `POST /api/replay` | 完整场景 → 出口说明、帧状态、事件与计数 |
| `POST /api/trace` | `{scenario, frame}` → 单帧逐跳及事件 |
| `POST /api/ports` | `{scenario, port}` → 占用和端口事件 |
| `POST /api/gate` | `{scenario, port, time}` → 该时刻所在的半开门窗 |
| `POST /api/compare` | `{base, candidate}` → 按帧对照两次回放 |
| `POST /api/admit`（别名 `POST /api/admission`） | 联合准入：场景 + 新流候选首发偏移 → 逐组合验收、排除证据与推荐偏移表 |
| `GET /api/admission-samples`、`GET /api/admission-sample/{name}` | 列出或读取联合准入请求样例（`coupled`、`blocked`） |
| `POST /api/seal`、`GET /api/archive/{checksum}` | 提交场景封存与获取交接件 |
| `POST /api/verify` | 交接件 → 摘要与独立复算结论 |

```bash
curl -sS -H 'Content-Type: application/json' --data-binary @examples/coupled.json \
  http://127.0.0.1:8768/api/replay
```

## 联合准入（有限首发偏移选组）

现场要在 `coupled` 那样已有周期控制帧（`clock`，类别 7，周期 40 µs）和突发遥测（`telemetry` 显式释放）的链路上加几条周期流，且每条新流只允许在给定的几个首发偏移中选择。验算台的联合准入入口消费同一个场景合同：

```json
{
  "scenario": { "…": "完整场景，端口门表、队列合同与已有流保持原样" },
  "admission": {
    "streams": [
      {"id": "grid-a", "class": 7, "bytes": 32, "deadline": 30,
       "path": ["inlet", "outlet"], "period": 40, "count": 4,
       "candidates": [2, 8, 13]},
      {"id": "grid-c", "class": 7, "bytes": 48, "deadline": 30,
       "path": ["inlet", "outlet"], "period": 40, "count": 4,
       "candidates": [4, 11, 12]}
    ],
    "limits": {"max_combinations": 256}
  }
}
```

入口先回放原场景得到逐帧基线，再对每条新流的每个候选做单流探针，随后按确定顺序枚举候选笛卡尔积，每组都用同一个引擎完整回放并给出：

- **新流验收**：范围内每一帧必须 `on-time`（末跳到达 ≤ 期限，含零余量）；`late`/`dropped`/`pending-expired` 为决定性排除，截止时仍 `pending`（期限晚于回放时限）记为范围未决。
- **已有流保护**：按 `流标识:序号` 逐帧对照基线——不得新增丢弃、不得由送达变为未送达，任何已送达帧的期限余量不得变小（含原本就晚到的帧）。
- **冲突与跨周期排队**：单流探针全过而联合组合失败的组合标记 `conflict`，并附同端口/同类队列的入队→发送等待、队中后继与丢弃时在队字节等证据；偏移行自带解析后的完整 `scenario` 与摘要，推荐组合另附全量事件报告和基线对照，可直接用 `/api/trace`、`/api/ports` 或“载入推荐组合到回放台”回到逐跳证据。
- **三种判定**：`admitted`（至少一组全过，推荐余量最大的一组）、`infeasible`（有限组合全部决定性排除，逐组给 `first_failure` 关键出口证据）、`undetermined`（组合空间超过 `max_combinations` 预算，或存在范围不足的未决组合；`reason` 分别为 `combination-budget`、`verification-range`、`input-range`）。

内置可直接回放的站点样例（`GET /api/admission-sample/coupled`，文件 `examples/admission-coupled.json`）在 `coupled` 原链路上加入 `grid-a`/`grid-c` 两条周期流（各 4 帧），9 组偏移中 7 组通过；**推荐偏移表为 `grid-a=8 µs`、`grid-c=12 µs`**：8 个新帧全部按时且最小余量 11 µs，`clock` 四帧到达 22/62/102/142、余量保持 6 µs，`telemetry`/`bulk`/`oversize` 的状态与余量与基线逐帧一致。`grid-a=13` 与 `grid-c=11/12` 这两组在单流探针中均可行，联合后却在下游出口相互挤占并级联跨周期错位：`clock:2..4` 余量由 6 恶化为 −4，`grid-a` 多帧晚到/未完成，是“单独都能过、一起就挤占”的排除证据。无可行解样例见 `examples/admission-blocked.json`（6 组全部排除，`block-x` 帧在 `outlet` 类别 0 队列遭遇 `queued_bytes=170/capacity=180` 的预算丢弃）。

命令行可直接复算并落盘完整结果：

```bash
python3 -m wiretide.admission examples/admission-coupled.json \
  --out examples/admission-coupled.result.json
```

网页端“联合准入”面板可选择样例、编辑请求、查看判定横幅与偏移表；点击任意偏移行即把该组解析后的场景载入左侧回放台并运行，证据面板同步列出违规、截止在途帧和队列挤占记录。

## 运行核验

自动化测试套件暂缓。`.project-runtime.json` 列出各工作流的有界线上合同检查，每项通过临时环回实例访问真实入口，文件操作使用临时目录。

```bash
python3 -m wiretide.inspection contention
python3 -m wiretide.inspection verify
python3 -m wiretide.inspection admission
```

`admission` 检查通过临时环回实例访问真实 `/api/admit`：锁定推荐偏移 `grid-a=8|grid-c=12` 与逐帧余量、单流探针、联合冲突证据、偏移场景到 `/api/trace` 的可追溯链，并覆盖无可行组合、预算未判定、范围未判定和非法输入 400。
