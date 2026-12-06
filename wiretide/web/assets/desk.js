const byId = (id) => document.getElementById(id);
const states = new Map([
  ['on-time', '按时'], ['late', '晚到'], ['dropped', '丢弃'],
  ['pending-expired', '未完成 · 已到期限'], ['pending', '未完成 · 尚有余量'],
]);
const eventNames = {enqueue: '入队', send: '发送', drop: '丢弃', delivered: '送达'};
const gateNames = {eligible: '当前允许', guard: '余窗不足', closed: '当前关门', 'no-fitting-window': '全周期无可用条目'};
const contentionNames = {
  contention: '竞争顺序变化', 'propagation-only': '仅传播时间变化（无竞争归因）',
  'deadline-only': '仅期限承诺变化（无竞争归因）', 'path-only': '仅路径变化（无竞争归因）',
  capacity: '队列容量变化', gate: '门表变化', release: '释放计划变化', rate: '线速变化',
  'frame-absent': '帧仅在一侧回放中出现', undetermined: '回放截止前证据不足',
  unchanged: '两侧回放无分歧',
};
const rulingNames = {
  'observed-blocker': '两侧事实确认：该对手占住本帧等待的发送位',
  'observed-order-flip': '两侧事实确认：相对发送顺序发生翻转',
  'observed-overtaken-rival': '两侧事实确认：本帧在仲裁中越过该对手',
  'ruled-out-by-arbitration-order': '已由观测到的仲裁顺序排除',
  'blocker-beyond-horizon': '决定性仲裁在回放截止之后，暂不能排除',
};
let baseline;
let current;
let replay;
let busy = false;
let comparison = null;
const controls = ['samples', 'run', 'compare', 'baseline', 'seal', 'trace', 'ports', 'gate', 'import', 'verify'];

async function request(path, value) {
  const options = value === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(value),
  };
  const response = await fetch(`/api/${path}`, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `请求失败 ${response.status}`);
  return data;
}

function status(text, error = false) {
  byId('message').textContent = text;
  byId('message').classList.toggle('error', error);
}

async function action(operation) {
  if (busy) return;
  busy = true;
  for (const id of controls) byId(id).disabled = true;
  try {
    await operation();
  } catch (error) {
    status(error.message, true);
  } finally {
    busy = false;
    for (const id of controls) byId(id).disabled = false;
  }
}

function fillOptions(select, pairs) {
  const old = select.value;
  select.replaceChildren(...pairs.map(([value, label]) => new Option(label, value)));
  if (pairs.some(([value]) => value === old)) select.value = old;
}

function rowCells(row, values) {
  for (const value of values) {
    const cell = row.insertCell();
    cell.textContent = value ?? '—';
  }
}

function paint(data) {
  byId('scene-title').textContent = data.title;
  byId('scene-detail').textContent = `${data.ports.length} 个出口 · ${data.frames.length} 帧 · 0–${data.horizon} µs`;
  byId('totals').replaceChildren(...Array.from(states, ([code, label]) => {
    const metric = document.createElement('div');
    metric.className = 'metric';
    metric.dataset.state = code;
    const amount = document.createElement('strong');
    amount.textContent = data.totals[code] ?? 0;
    const caption = document.createElement('small');
    caption.textContent = label;
    metric.append(caption, amount);
    return metric;
  }));
  const body = byId('frames');
  body.replaceChildren();
  const changedSet = new Set(comparison?.result.changed_frames ?? []);
  for (const frame of data.frames) {
    const row = body.insertRow();
    rowCells(row, [frame.id, states.get(frame.status), frame.release, frame.deadline, frame.arrival, frame.slack]);
    row.cells[1].className = `state-${frame.status}`;
    const cell = row.insertCell();
    if (comparison && changedSet.has(frame.id)) {
      const link = document.createElement('button');
      link.type = 'button';
      link.className = 'attribution-link';
      link.textContent = '归因 ↗';
      link.addEventListener('click', () => action(() => openAttribution(frame.id)));
      cell.append(link);
    } else {
      cell.textContent = '—';
    }
  }
  fillOptions(byId('frame'), data.frames.map(({id}) => [id, id]));
  fillOptions(byId('port'), data.ports.map(({port}) => [port, port]));
  byId('at').max = data.horizon;
  if (Number(byId('at').value) > data.horizon) byId('at').value = data.horizon;
  renderTimeline();
}

function renderTimeline() {
  if (!replay) return;
  const canvas = byId('timeline');
  const width = canvas.clientWidth;
  const height = replay.ports.length * 27 + 32;
  const scale = window.devicePixelRatio || 1;
  canvas.style.height = `${height}px`;
  canvas.width = width * scale;
  canvas.height = height * scale;
  const ctx = canvas.getContext('2d');
  ctx.scale(scale, scale);
  ctx.font = '11px monospace';
  const start = Math.min(120, width * 0.3);
  const end = width - 28;
  const x = (t) => start + Math.min(t, replay.horizon) / replay.horizon * (end - start);
  const ticks = Math.min(replay.horizon, width < 430 ? 3 : 6);
  for (let i = 0; i <= ticks; i += 1) {
    const time = Math.round(replay.horizon * i / ticks);
    ctx.fillStyle = '#2a3a46';
    ctx.fillRect(x(time), 9, 1, height - 34);
    ctx.fillStyle = '#a1b4c2';
    ctx.textAlign = 'center';
    ctx.fillText(`${time}`, x(time), height - 9);
  }
  ctx.textAlign = 'left';
  ctx.fillText('µs', end + 9, height - 9);
  const names = new Map(replay.ports.map(({port}, i) => [port, i]));
  for (const [port, index] of names) {
    const y = 12 + index * 27;
    ctx.fillStyle = '#a1b4c2';
    ctx.fillText(port, 0, y + 11, start - 7);
    ctx.fillStyle = '#263641';
    ctx.fillRect(start, y, end - start, 15);
  }
  for (const event of replay.events) {
    if (event.kind !== 'send') continue;
    ctx.fillStyle = event.class === 7 ? '#87f0c7' : event.class === 4 ? '#92baf6' : '#ffcf82';
    ctx.fillRect(x(event.at), 12 + names.get(event.port) * 27, Math.max(1, x(event.end) - x(event.at)), 15);
  }
}

function output(lines) {
  const text = document.createElement('pre');
  text.className = 'inspection-output';
  text.textContent = lines.join('\n');
  byId('inspection').replaceChildren(text);
}

function eventLine(event) {
  const label = `${event.at} µs  ${eventNames[event.kind]}  ${event.frame}  ${event.port ?? '末端'}`;
  if (event.kind === 'send') return `${label}  发至 ${event.end}，下一跳 ${event.arrival}，门表 ${event.window.cycle}/${event.window.slot}`;
  if (event.kind === 'enqueue') return `${label}  等待 ${event.queued_bytes} B，${gateNames[event.gate_reason]}，最早 ${event.gate_earliest ?? '—'}`;
  if (event.kind === 'drop') return `${label}  已等候 ${event.queued_bytes} B，新增 ${event.octets} B，预算 ${event.capacity} B`;
  return label;
}

function brief(side) {
  if (!side) return '缺席';
  return `${states.get(side.status) ?? side.status}｜释放 ${side.release}｜期限 ${side.deadline}｜到达 ${side.arrival ?? '—'}｜余量 ${side.slack ?? '—'} µs`;
}

function hopLines(side, hops) {
  const lines = [`【${side}】`];
  if (!hops.length) {
    lines.push('  该侧无此帧的逐跳事实。');
    return lines;
  }
  for (const hop of hops) {
    lines.push(`  出口 ${hop.port}（第 ${hop.hop} 跳）入队 ${hop.enqueue_at} µs，类别 ${hop.class}，队中 ${hop.queued_bytes} B，线路空闲 ${hop.line_free_at}，门表口径 ${gateNames[hop.gate_reason] ?? hop.gate_reason}（最早 ${hop.gate_earliest ?? '—'}）`);
    if (hop.send_at !== undefined) {
      lines.push(`    发送 ${hop.send_at} → ${hop.send_end} µs，下一跳到达 ${hop.next_arrival}，门表 ${hop.window.cycle}/${hop.window.slot}`);
    }
    if (hop.dropped_at !== undefined) lines.push(`    丢弃于 ${hop.dropped_at} µs（容量 ${hop.capacity} B）`);
    if (hop.rivals.length) {
      lines.push(`    同出口对手：${hop.rivals.map((rival) => `${rival.frame}（${rival.state}，入队 ${rival.enqueue_at ?? '—'}）`).join('；')}`);
    }
  }
  return lines;
}

async function openAttribution(frame) {
  if (!comparison) throw new Error('请先完成一次对照。');
  const report = await request('contention', {
    base: comparison.base, candidate: comparison.candidate, frame,
  });
  const lines = [];
  lines.push(`竞争归因 · ${frame}`);
  lines.push(`结论：${contentionNames[report.classification] ?? report.classification}${report.resolved ? '（证据充分，已锁定）' : '（证据不足，存在候选或缺失事实）'}`);
  if (report.divergence_port) lines.push(`两侧最早共同分歧出口：${report.divergence_port}`);
  lines.push(`期限结果 基准：${brief(report.deadline_outcome.base)}`);
  lines.push(`期限结果 对照：${brief(report.deadline_outcome.candidate)}`);
  if (report.deadline_outcome.slack_delta !== null) {
    lines.push(`余量差：${report.deadline_outcome.slack_delta} µs`);
  }
  if (report.input_changes.length) {
    lines.push('输入差异：' + report.input_changes.map((change) => {
      const where = change.port ? `出口 ${change.port}` : `流 ${change.stream ?? ''}`;
      return `${where} ${change.kind}${change.base !== undefined ? ` ${change.base}→${change.candidate}` : ''}`;
    }).join('；'));
  }
  lines.push(...hopLines('基准', report.hops.base));
  lines.push(...hopLines('对照', report.hops.candidate));
  if (report.candidates.length) {
    lines.push('竞争候选：');
    for (const candidate of report.candidates) {
      const mark = candidate.viable ? '仍成立' : '已排除';
      lines.push(`  · ${candidate.rival} 在 ${candidate.egress_port} —— ${mark}｜${rulingNames[candidate.ruling] ?? candidate.ruling}`);
      lines.push(`      入队（基准 ${candidate.shared_fact.base_enqueue_at ?? '—'} → 对照 ${candidate.shared_fact.candidate_enqueue_at ?? '—'}）`);
      for (const link of candidate.propagation_lineage) {
        lines.push(`      传播记录 ${link.frame}：${link.upstream_port} 发完 ${link.send_end} → 传播 ${link.propagation} µs → ${link.downstream_port} 入队 ${link.enqueue_at ?? '截止后未观测'}`);
      }
      for (const missing of candidate.missing_facts) {
        lines.push(`      缺失事实：${missing.frame} 在 ${missing.upstream_port} 的入队预定 ${missing.scheduled_at} µs，晚于回放截止 ${missing.horizon}`);
      }
    }
  }
  for (const watch of report.watch_beyond_horizon) {
    const where = watch.egress_port ?? watch.upstream_port;
    const detail = watch.shape === 'in-flight'
      ? `已发（发完 ${watch.send_end}），入队预定 ${watch.scheduled_arrival} µs`
      : `已在 ${watch.egress_port} 入队（${watch.enqueue_at} µs）但截止前未取得发送仲裁`;
    lines.push(`需续看：${watch.frame} 在 ${where} —— ${detail}，回放截止 ${watch.horizon} µs`);
  }
  for (const missing of report.missing_facts) {
    lines.push(`缺失事实：${missing.frame} 的 ${missing.kind}（截止 ${missing.horizon} µs）`);
  }
  output(lines);
  status(`已展开 ${frame} 的两侧竞争归因。`);
}

async function run() {
  const value = JSON.parse(byId('scenario').value);
  const result = await request('replay', value);
  current = value;
  replay = result;
  byId('download').hidden = true;
  byId('inspection').replaceChildren();
  paint(replay);
  status(`已完成回放 · ${replay.events.length} 条事件`);
}

function runningScenario() {
  if (!current) throw new Error('请先运行一个场景。');
  return current;
}

async function loadSample() {
  const value = await request(`sample/${encodeURIComponent(byId('samples').value)}`);
  byId('scenario').value = JSON.stringify(value, null, 2);
  await run();
}

function upload(id, handler) {
  byId(id).addEventListener('change', (event) => {
    const file = event.target.files[0];
    event.target.value = '';
    if (file) action(async () => {
      if (file.size > 5 * 1024 * 1024) throw new Error('文件超过 5 MB。');
      await handler(await file.text());
    });
  });
}

byId('samples').addEventListener('change', () => action(loadSample));
byId('run').addEventListener('click', () => action(run));
upload('import', async (text) => { byId('scenario').value = text; await run(); });
upload('verify', async (text) => {
  const {checksum, totals} = await request('verify', JSON.parse(text));
  output([`封存件 ${checksum.slice(0, 16)} 已通过复算`, ...Array.from(states, ([key, label]) => `${label} ${totals[key] ?? 0}`)]);
  status('交接件核验通过。');
});
byId('baseline').addEventListener('click', () => action(() => {
  baseline = runningScenario();
  byId('base-info').textContent = `当前基准 · ${baseline.title}`;
  status('已固定本次回放输入作为对照基准。');
}));
byId('compare').addEventListener('click', () => action(async () => {
  if (!baseline) throw new Error('请先运行场景并设为对照基准。');
  const result = await request('compare', {base: baseline, candidate: runningScenario()});
  comparison = {base: baseline, candidate: runningScenario(), result};
  const changed = result.rows.filter((row) => row.changed);
  output([`发生变化 ${result.changed} 帧 / 共 ${result.rows.length} 帧`,
    '点击下方帧交付表的“归因”可回看两侧竞争事实。',
    ...changed.map((row) => {
      const before = states.get(row.base?.status) ?? '缺席';
      const after = states.get(row.candidate?.status) ?? '缺席';
      return `${row.frame}  ${before} → ${after}  余量变化 ${row.slack_delta ?? '—'} µs`;
    })]);
  status('已完成对照，可对变化帧逐项做竞争归因。');
}));
byId('seal').addEventListener('click', () => action(async () => {
  const {checksum} = await request('seal', runningScenario());
  const link = byId('download');
  link.href = `/api/archive/${checksum}`;
  link.hidden = false;
  status(`已封存当前回放 · ${checksum.slice(0, 16)}`);
}));
byId('trace').addEventListener('click', () => action(async () => {
  const data = await request('trace', {scenario: runningScenario(), frame: byId('frame').value});
  output([`${data.frame.id}  ${states.get(data.frame.status)}  路径 ${data.frame.path.join(' → ')}`,
    ...data.hops.map((hop) => `${hop.port}  排队 ${hop.wait ?? '—'} µs`), ...data.events.map(eventLine)]);
  status('帧轨迹已展开。');
}));
byId('ports').addEventListener('click', () => action(async () => {
  const data = await request('ports', {scenario: runningScenario(), port: byId('port').value});
  output([`${data.port}  观察期内占线 ${data.busy_us} µs`, ...data.events.map(eventLine)]);
  status('出口占用明细已展开。');
}));
byId('gate').addEventListener('click', () => action(async () => {
  const time = byId('at').valueAsNumber;
  const data = await request('gate', {scenario: runningScenario(), port: byId('port').value, time});
  const win = data.window;
  output([`${data.port}  周期 ${data.period} µs，相位 ${data.phase} µs，速率 ${data.rate_mbps} Mb/s`,
    `${time} µs 属于周期 ${win.cycle} / 条目 ${win.slot}，区间 [${win.start}, ${win.end})`,
    `开放类别 ${win.open.join('、') || '全部关闭'}，传输最迟于 ${win.usable_until} µs 完成`]);
  status('门窗已展开。');
}));
window.addEventListener('resize', renderTimeline);
action(async () => {
  const samples = await request('samples');
  fillOptions(byId('samples'), Object.entries(samples));
  byId('samples').value = 'coupled';
  await loadSample();
});
