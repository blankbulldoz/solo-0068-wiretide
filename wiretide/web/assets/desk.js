const byId = (id) => document.getElementById(id);
const states = new Map([
  ['on-time', '按时'], ['late', '晚到'], ['dropped', '丢弃'],
  ['pending-expired', '未完成 · 已到期限'], ['pending', '未完成 · 尚有余量'],
]);
const eventNames = {enqueue: '入队', send: '发送', drop: '丢弃', delivered: '送达'};
const gateNames = {eligible: '当前允许', guard: '余窗不足', closed: '当前关门', 'no-fitting-window': '全周期无可用条目'};
let baseline;
let current;
let replay;
let busy = false;
const controls = ['samples', 'run', 'compare', 'baseline', 'seal', 'trace', 'ports', 'gate', 'import', 'verify', 'admit-samples', 'admit-run'];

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

function eventLine(event) {
  const label = `${event.at} µs  ${eventNames[event.kind]}  ${event.frame}  ${event.port ?? '末端'}`;
  if (event.kind === 'send') return `${label}  发至 ${event.end}，下一跳 ${event.arrival}，门表 ${event.window.cycle}/${event.window.slot}`;
  if (event.kind === 'enqueue') return `${label}  等待 ${event.queued_bytes} B，${gateNames[event.gate_reason]}，最早 ${event.gate_earliest ?? '—'}`;
  if (event.kind === 'drop') return `${label}  已等候 ${event.queued_bytes} B，新增 ${event.octets} B，预算 ${event.capacity} B`;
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

/* ---------------- 联合准入入口 ---------------- */
const admitDecision = {
  pass: ['通过', 'decision-pass'],
  fail: ['排除', 'decision-fail'],
  inconclusive: ['未判定', 'decision-inconclusive'],
};
let admitResult = null;
let selectedComboIndex = null;

function admitStatus(text, error = false) {
  const el = byId('admit-message');
  el.textContent = text;
  el.classList.toggle('error', error);
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

async function loadAdmitSample(name) {
  const doc = await request(`admission-sample/${encodeURIComponent(name)}`);
  byId('admit-input').value = JSON.stringify(doc, null, 2);
  await runAdmit();
}

async function runAdmit() {
  let value;
  try {
    value = JSON.parse(byId('admit-input').value);
  } catch (error) {
    throw new Error(`准入请求 JSON 解析失败：${error.message}`);
  }
  const result = await request('admit', value);
  admitResult = result;
  selectedComboIndex = result.recommended ? result.recommended.index
    : (result.combos.length ? result.combos[0].index : null);
  renderAdmit(result);
  admitStatus(result.summary);
}

function renderAdmit(result) {
  const verdictText = {admitted: '准入通过', infeasible: '无可行组合', undetermined: '未判定'}[result.verdict] || result.verdict;
  const banner = byId('admit-verdict');
  banner.replaceChildren();
  const box = el('div', `verdict-banner verdict-${result.verdict}`);
  box.append(el('span', 'verdict-tag', verdictText));
  const meta = el('div', 'verdict-meta');
  const probePass = result.solo.filter((probe) => probe.decision === 'pass').length;
  const stats = [
    `候选空间 <b>${result.plan.space_size}</b> 组`,
    `预算 <b>${result.plan.max_combinations}</b>`,
    `已枚举 <b>${result.plan.evaluated ?? 0}</b>`,
    `单流探针 <b>${result.solo.length}</b>（通过 ${probePass}）`,
    `联合冲突 <b>${result.conflicts.length}</b> 组`,
  ];
  meta.innerHTML = stats.join(' · ');
  if (result.undetermined?.message) meta.append(el('div', null, result.undetermined.message));
  box.append(meta);
  banner.append(box);

  const recommendWrap = byId('admit-recommend');
  recommendWrap.replaceChildren();
  if (result.recommended) {
    const rec = result.recommended;
    const card = el('div', 'recommend-card');
    card.append(el('h3', null, `推荐偏移表 #${rec.index} · 新流逐帧按时，最小期限余量 ${rec.min_new_slack} µs`));
    const chips = el('div', 'offset-chips');
    for (const [stream, offset] of Object.entries(rec.offsets)) {
      chips.append(el('span', 'offset-chip', `${stream} 首发 = ${offset} µs`));
    }
    card.append(chips);
    card.append(el('p', 'evidence-note', `该偏移表的完整场景摘要 ${rec.scenario_checksum.slice(0, 16)}…，与下方偏移行、同一份 scenario 及逐跳事件一一对应。`));
    const actions = el('div', 'recommend-actions');
    const loadButton = el('button', null, '载入推荐组合到回放台并复核逐跳证据');
    loadButton.type = 'button';
    loadButton.addEventListener('click', () => action(() => selectCombo(rec.index)));
    actions.append(loadButton);
    card.append(actions);
    recommendWrap.append(card);
  }

  const body = byId('admit-combos');
  body.replaceChildren();
  for (const combo of result.combos) {
    const row = body.insertRow();
    row.dataset.index = String(combo.index);
    if (combo.index === selectedComboIndex) row.className = 'selected';
    rowCells(row, [combo.index, combo.label, '', combo.min_new_slack ?? '—', '', '', '']);
    const [label, cls] = admitDecision[combo.decision] || [combo.decision, ''];
    row.cells[2].textContent = label;
    row.cells[2].className = cls;
    row.cells[4].textContent = combo.solo_all_pass ? '全部通过' : '存在失败';
    row.cells[4].className = combo.solo_all_pass ? 'solo-ok' : 'solo-no';
    row.cells[5].textContent = combo.conflict ? '⚠ 单流过、联合挤' : '—';
    row.cells[5].className = combo.conflict ? 'conflict-flag' : '';
    const first = combo.first_failure;
    row.cells[6].textContent = first ? `${first.code} @ ${first.frame}`
      : combo.decision === 'pass' ? '全部满足' : '—';
    row.tabIndex = 0;
    row.setAttribute('aria-label', `组合 #${combo.index} ${combo.label}，${admitDecision[combo.decision]?.[0] || combo.decision}，回车载入场景与证据`);
    const activate = () => action(() => selectCombo(combo.index));
    row.addEventListener('click', activate);
    row.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        activate();
      }
    });
  }
  if (!result.combos.length) {
    const row = body.insertRow();
    rowCells(row, ['—', '预算/范围未枚举联合组合，见上方判定说明', '', '', '', '', '']);
  }
  renderAdmitEvidence(result.combos.find((combo) => combo.index === selectedComboIndex) || null);
}

function formatContention(record) {
  if (record.kind === 'queue-drop') {
    return `队列丢弃 ${record.at} µs ${record.frame} @${record.port} c${record.class}：等候 ${record.queued_bytes} B / 预算 ${record.capacity} B，本帧 ${record.octets} B，在队 ${record.occupants.join(', ') || '空'}`;
  }
  return `跨周期排队 ${record.frame} @${record.port} c${record.class} 第${record.hop}跳：`
    + `入队 ${record.enqueued_at} → 发送 ${record.sent_at}（等待 ${record.wait_us} µs），发至 ${record.send_end}，下一跳到达 ${record.next_arrival}`
    + (record.frames_still_queued_after?.length ? `；发送后队中仍有 ${record.frames_still_queued_after.join(', ')}` : '');
}

function renderAdmitEvidence(combo) {
  const wrap = byId('admit-evidence');
  wrap.replaceChildren();
  if (!combo) return;
  const block = el('div', 'evidence-block');
  block.append(el('h3', null, `#${combo.index} ${combo.label} · 验收与出口证据（点击任意偏移行可切换）`));

  if (combo.cutoff && (combo.cutoff.in_flight.length || combo.cutoff.queued.length)) {
    block.append(el('p', 'evidence-note',
      `验算截止 ${combo.cutoff.horizon} µs 时未送达帧的明确处置（含已有流）：`));
    const chips = el('div', 'cutoff-list');
    for (const item of combo.cutoff.queued) {
      chips.append(el('span', 'cutoff-item',
        `排队 ${item.frame} @${item.port} 自 ${item.enqueued_at}（${item.status}${item.new ? '·新流' : '·已有流'}）`));
    }
    for (const item of combo.cutoff.in_flight) {
      chips.append(el('span', 'cutoff-item',
        `在途 ${item.frame} @${item.port} ${item.phase}：发至 ${item.send_end}，下一跳到达 ${item.next_arrival}（${item.new ? '新流' : '已有流'}）`));
    }
    block.append(chips);
  }

  const lines = [];
  if (combo.violations.length) {
    for (const violation of combo.violations) {
      lines.push(`[${violation.scope}] ${violation.code}  ${violation.frame}  ${JSON.stringify(violation.detail)}`);
    }
  } else {
    lines.push('硬条件全部满足：新流逐帧 on-time，已有流无新增丢弃/晚到，已送达帧余量逐帧不变。');
  }
  const first = combo.first_failure;
  if (first) {
    lines.push('', `-- 关键出口证据：${first.code} @ ${first.frame} 的逐跳事件 --`);
    for (const event of first.events) lines.push(eventLine(event));
    if (first.drop) lines.push(`出口丢弃证据见上 drop 事件（容量/在队字节齐备）。`);
    for (const wait of first.queue_waits) {
      lines.push(`队列等待 ${wait.frame} @${wait.port} 第${wait.hop}跳：入队 ${wait.enqueued_at} → 发送 ${wait.sent_at}，等待 ${wait.wait_us} µs`);
    }
  }
  if (combo.contention?.length) {
    lines.push('', '-- 下游挤占与跨周期排队证据 --');
    for (const record of combo.contention) lines.push(formatContention(record));
  }
  block.append(el('pre', 'inspection-output', lines.join('\n')));

  const loadButton = el('button', null, '把该偏移组合的完整场景载入左侧回放台');
  loadButton.type = 'button';
  loadButton.addEventListener('click', () => action(() => selectCombo(combo.index)));
  block.append(loadButton);
  wrap.append(block);
}

async function selectCombo(index) {
  if (!admitResult) return;
  const combo = admitResult.combos.find((item) => item.index === index);
  if (!combo) return;
  selectedComboIndex = index;
  for (const row of byId('admit-combos').rows) {
    row.classList.toggle('selected', Number(row.dataset.index) === index);
  }
  renderAdmitEvidence(combo);
  byId('scenario').value = JSON.stringify(combo.scenario, null, 2);
  await run();
  status(`已从偏移表 #${index}（${combo.label}）载入同一份场景并完成回放；可在下方帧表/轨迹中复核逐跳证据。`);
  document.querySelector('.layout').scrollIntoView({behavior: 'smooth', block: 'start'});
}

byId('admit-samples').addEventListener('change', () => action(() => loadAdmitSample(byId('admit-samples').value)));
byId('admit-run').addEventListener('click', () => action(runAdmit));

action(async () => {
  const samples = await request('samples');
  fillOptions(byId('samples'), Object.entries(samples));
  byId('samples').value = 'coupled';
  await loadSample();
  const admitSamples = await request('admission-samples');
  fillOptions(byId('admit-samples'), Object.entries(admitSamples));
  await loadAdmitSample('coupled');
});
