const byId = (id) => document.getElementById(id);
const states = new Map([
  ['on-time', '按时'], ['late', '晚到'], ['dropped', '丢弃'],
  ['pending-expired', '未完成 · 已到期限'], ['pending', '未完成 · 尚有余量'],
]);
const eventNames = {enqueue: '入队', send: '发送', drop: '丢弃', delivered: '送达', rejected: '拒收'};
const reasonNames = {
  accepted: '窗内接受', duplicate: '重复副本',
  'duplicate-or-late': '重复或已滑出窗口', 'ahead-of-window': '超出接收窗前缘',
};
const gateNames = {eligible: '当前允许', guard: '余窗不足', closed: '当前关门', 'no-fitting-window': '全周期无可用条目'};
let baseline;
let current;
let replay;
let busy = false;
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
  renderWarnings(data);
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
  for (const frame of data.frames) {
    const row = body.insertRow();
    rowCells(row, [frame.id, states.get(frame.status), frame.release, frame.deadline, frame.arrival, frame.slack]);
    row.cells[1].className = `state-${frame.status}`;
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

function renderWarnings(data) {
  const box = byId('warnings');
  box.replaceChildren();
  if (!data.warnings || data.warnings.length === 0) {
    box.hidden = true;
    return;
  }
  box.hidden = false;
  for (const warning of data.warnings) {
    const line = document.createElement('p');
    line.className = `warning-line warning-${warning.code === 'window-spans-full-modulus' ? 'config' : 'reuse'}`;
    line.textContent = warning.message;
    box.append(line);
  }
}

function eventLine(event) {
  const copy = event.copy ? ` 副本 ${event.copy.toUpperCase()}` : '';
  const label = `${event.at} µs  ${eventNames[event.kind]}  ${event.frame}${copy}  ${event.port ?? '末端'}`;
  if (event.kind === 'send') return `${label}  发至 ${event.end}，下一跳 ${event.arrival}，门表 ${event.window.cycle}/${event.window.slot}`;
  if (event.kind === 'enqueue') return `${label}  等待 ${event.queued_bytes} B，${gateNames[event.gate_reason]}，最早 ${event.gate_earliest ?? '—'}`;
  if (event.kind === 'drop') return `${label}  已等候 ${event.queued_bytes} B，新增 ${event.octets} B，预算 ${event.capacity} B`;
  if (event.kind === 'rejected') return `${label}  序号 ${event.sequence}（模 ${event.modulus}），${reasonNames[event.reason] ?? event.reason}${event.ambiguous ? '，序号复用存在歧义' : ''}`;
  if (event.kind === 'delivered' && event.sequence !== undefined) return `${label}  序号 ${event.sequence}（模 ${event.modulus}），窗基 ${event.window_base}，${reasonNames[event.reason] ?? event.reason}${event.ambiguous ? '，序号复用存在歧义' : ''}`;
  return label;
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
  const changed = result.rows.filter((row) => row.changed);
  output([`发生变化 ${result.changed} 帧 / 共 ${result.rows.length} 帧`, ...changed.map((row) => {
    const before = states.get(row.base?.status) ?? '缺席';
    const after = states.get(row.candidate?.status) ?? '缺席';
    return `${row.frame}  ${before} → ${after}  余量变化 ${row.slack_delta ?? '—'} µs`;
  })]);
  status('已完成对照。');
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
  const lines = [`${data.frame.id}  ${states.get(data.frame.status)}  路径 ${data.frame.path.join(' → ')}`];
  if (data.protected) {
    for (const copy of data.copies) {
      lines.push(`副本 ${copy.label?.toUpperCase() ?? 'A'}：${copy.hops.map((hop) => `${hop.port}(${hop.state})`).join(' → ') || '未上链路'}`);
      if (copy.sink) lines.push(`  末端 ${eventNames[copy.sink.kind]} @ ${copy.sink.at} µs，序号 ${copy.sink.sequence}，${reasonNames[copy.sink.reason] ?? copy.sink.reason}${copy.sink.ambiguous ? '（歧义）' : ''}`);
      lines.push(...copy.events.map(eventLine));
    }
  } else {
    lines.push(...data.hops.map((hop) => `${hop.port}  排队 ${hop.wait ?? '—'} µs`), ...data.events.map(eventLine));
  }
  output(lines);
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
