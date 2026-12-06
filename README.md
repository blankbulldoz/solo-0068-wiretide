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

### 竞争归因

逐帧对照只给出余量差，竞争归因进一步回答“是谁先变、如何传到这一帧”。在完成对照后，帧交付表中发生变化的帧会出现“归因”入口，点击即可回看两侧事实。归因只采用两次回放中真实记录的事件，不会把两侧恰巧最早不同的任意日志当作唯一原因：

- 每个候选竞争链给出各边出口、入队与发送的关键时刻、当时占线或排队的对手，以及上游“发完 → 传播 → 下游入队”的身份与传播记录。
- 当两侧都观测到决定性仲裁时，按真实发送顺序锁定唯一对手并标记 `resolved`；纯传播、纯期限、纯路径变化若没有仲裁顺序翻转，分别归为 `propagation-only`、`deadline-only`、`path-only`，不做竞争归因。
- 当存在多条竞争链，或决定性仲裁落在回放截止之后时，输出全部仍成立的候选与明确的缺失事实（`watch_beyond_horizon` 指出需要续看的出口与时刻），结论保持 `resolved=false`。

内置复测材料分两组：`rival-*` 只改一条上游传播时间并最终翻转 `trunk` 竞争顺序；`twin-*` 是两个并发变化都可能解释结果的场景，`*-full` 为全证据可锁定，`*-cut` 把决定性证据留在回放截止线之后，两侧已看到的期限差与出口摘要保持一致，但两个候选仍同时成立。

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
| `POST /api/contention` | `{base, candidate, frame}` → 该帧两侧竞争归因、候选链与缺失事实 |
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
python3 -m wiretide.inspection contention_attribution
python3 -m wiretide.inspection verify
```
