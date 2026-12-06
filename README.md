# 帧汐 · Wiretide

帧汐是一座离线使用的以太网出口门控验算台。它接收固定转发路径、周期门表和帧计划，回放非抢占式存储转发，给出逐帧送达、队列丢弃以及期限余量。工程规则见 [PROJECT_SPEC.md](PROJECT_SPEC.md)。

## 启动

使用 Python 3.10 或更新版本。Python 服务与网页均无第三方依赖。

```bash
python3 -m compileall -q wiretide
python3 -m wiretide --port 8768
```

浏览器打开 `http://127.0.0.1:8768/`。选择错位门窗、分支合流、周期边界或双发保护场景，也可导入 `examples/` 中的 JSON。修改输入后点击运行。帧轨迹可以复核每一跳，总览显示当前回放范围内的物理出口占用。编辑文本需要再次运行才会更新这些结果。

对照时先完成一次回放并设为基准，再运行修改后的输入。封存当前回放后可下载交接件，使用“核验交接件”上传；文件默认写入 `.wiretide-archive/`，可用 `--archive` 改目录。输入和归档均在本地处理。

## 输入与接口

场景包含 `title`、`horizon`、`ports`、`streams`。每个出口声明源节点、目标节点、速率、传播时间、队列字节容量及门表。门表由 `phase` 与 `slots` 组成。开放类别采用 0–7，较大的类别优先。同类按入队顺序处理。同刻入队按流标识、帧序号排序。流声明固定路径、线上字节数、相对期限及释放时间数组，或由 `first`、`period`、`count` 构成的周期计划。时间单位为 µs。回放范围不超过 2,000,000 µs，展开最多 320 帧，并受总工作量预算约束。

### 可选双发保护

流可加 `protection` 块开启双发保护。开启后每次释放在主路径 `path` 与 `redundant_path` 上各发一份副本（分别标记 `a`、`b`），两份副本各自参加经过出口的真实仲裁与缓冲竞争；两条路径可在中途汇合，汇合出口的入队、占线和丢弃事件同时计入两份副本。冗余路径必须与主路径跳数相同、自同一源节点分叉、回到同一目的节点，且首跳出口不同。

| 字段 | 含义 |
| --- | --- |
| `redundant_path` | 冗余副本 `b` 的显式端口序列，约束与主路径相同 |
| `sequence_modulus` | 末端序号模数，2–256；线上序号按其循环 |
| `receive_window` | 有限接收窗长度，1 至模数；接受窗内未见的乱序帧，拒绝重复与已滑出窗口的迟到副本 |

末端按流维护接收窗：窗内未见过的序号接受（含乱序），重复副本与已经滑出窗口的迟到副本拒收；两份同刻到达时稳定选择主副本 `a`。接收窗长度小于模数时存在保护间隔，旧副本不可能在一个序号复用周期后回到窗内；接收窗长度等于模数时没有保护间隔，回放会在结果 `warnings` 中给出 `window-spans-full-modulus` 配置提示，并在真实出现序号复用碰撞时逐条给出 `sequence-reuse-ambiguity`，标明接收语义存在歧义。`examples/protected.json` 演示路径丢弃、倒序、滑窗拒收与跨模数回绕，`examples/ambiguous.json` 演示复用歧义；逐副本物理轨迹用帧轨迹接口按 `a`、`b` 展开。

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
python3 -m wiretide.inspection protection
python3 -m wiretide.inspection ambiguity
python3 -m wiretide.inspection verify
```
