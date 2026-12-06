# 帧汐 · Wiretide

帧汐是一座离线使用的以太网出口门控验算台。它接收固定转发路径、周期门表和帧计划，回放非抢占式存储转发，给出逐帧送达、队列丢弃以及期限余量。工程规则见 [PROJECT_SPEC.md](PROJECT_SPEC.md)。

## 启动

使用 Python 3.10 或更新版本。Python 服务与网页均无第三方依赖。

```bash
python3 -m compileall -q wiretide
python3 -m wiretide --port 8768
```

浏览器打开 `http://127.0.0.1:8768/`。选择错位门窗、分支合流、周期边界、帧抢占证明或连续抢占值班回放场景，也可导入 `examples/` 中的 JSON。修改输入后点击运行。帧轨迹可以复核每一跳，总览显示当前回放范围内的物理出口占用。编辑文本需要再次运行才会更新这些结果。

对照时先完成一次回放并设为基准，再运行修改后的输入。封存当前回放后可下载交接件，使用“核验交接件”上传；文件默认写入 `.wiretide-archive/`，可用 `--archive` 改目录。输入和归档均在本地处理。

## 输入与接口

场景包含 `title`、`horizon`、`ports`、`streams`。每个出口声明源节点、目标节点、速率、传播时间、队列字节容量及门表。门表由 `phase` 与 `slots` 组成。开放类别采用 0–7，较大的类别优先。同类按入队顺序处理。同刻入队按流标识、帧序号排序。流声明固定路径、线上字节数、相对期限及释放时间数组，或由 `first`、`period`、`count` 构成的周期计划。时间单位为 µs。回放范围不超过 2,000,000 µs，展开最多 320 帧，并受总工作量预算约束。

出口可另加可选的 `preemption` 对象启用帧抢占：`min_fragment_bytes`（最小分片字节，须为粒度的整数倍）、`fragment_granularity`（分片粒度）、`fragment_overhead`（每片额外线上字节）。启用出口上，高优先级队首在切口完成时刻自身满足门窗与保护带时，可让在发的低优先级帧于合法分片边界让出链路；已发字节不重发，剩余部分遇关门在后续条目续传；分片帧每片计入额外开销，短帧与整帧发送不计。下游只在末片发完加传播时间后收到一次完整帧。未配置抢占的出口沿用整帧非抢占行为。值班回放场景由 `python3 -m wiretide.duty --out examples/preempt-duty.json` 生成，1.8 秒回放重复同一组连续抢占突发，报告导出应在 2 秒内完成。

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
python3 -m wiretide.inspection preemption
python3 -m wiretide.inspection duty
python3 -m wiretide.inspection verify
```
