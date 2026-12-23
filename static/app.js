'use strict';
const $ = (s) => document.querySelector(s),
  modal = $('dialog');
const e = (v) =>
  String(v ?? '').replace(/[&<>"']/g, (c) => '&#' + c.charCodeAt(0) + ';');
const paths = {
  investigation: 'M10 3a7 7 0 1 0 0 14 7 7 0 1 0 0-14M15 15l6 6',
  history: 'M3 6h18M3 12h18M3 18h18',
  audit: 'M4 4v5h5M4 9a9 9 0 1 1-1 6M12 7v5l3 2',
  db: 'M3 6a9 3 0 1 0 18 0 9 3 0 1 0-18 0v12a9 3 0 0 0 18 0V6M3 12a9 3 0 0 0 18 0',
  bars: 'M4 20V9h3v11zM11 20V3h3v17zM18 20v-7h3v7z',
  delta: 'M3 6h17l-4-4M20 18H3l4 4',
  alert: 'M12 3 2 21h20L12 3ZM12 10v4M12 17h.01',
  plan: 'M6 3h12v18H6zM9 9h6M9 13h6M9 17h3',
  arrow: 'M3 12h18l-5-5M21 12l-5 5',
  plus: 'M5 12h14M12 5v14',
  check: 'M3 12l6 6L21 5',
};
const icon = (k) =>
  `<svg width="17" height="17" viewBox="0 0 24 24" stroke="currentColor" fill="none" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${paths[k]}"/></svg>`;
const scenarios = {
  whitespace: 'Padded customer keys',
  balanced: 'Offsetting join errors',
  duplicate: 'Duplicate customers',
  missing: 'Missing customer',
  schema: 'Schema drift',
  spike: 'Revenue spike',
  clean: 'Clean batch',
  deletion: 'Missing source order',
  tamper: 'Altered amount',
  remap: 'Reassigned customer',
  currency: 'Currency mismatch',
  custom: 'Upload CSV files',
};
const statuses = {
  open: 'Awaiting approval',
  passed: 'Passed',
  rejected: 'Rejected',
  resolved: 'Resolved',
  blocked: 'Blocked',
};
const views = {
  investigation: 'Investigation',
  history: 'Run history',
  audit: 'Audit log',
};
const badge = (s) =>
  `<span class="badge ${e(s)}"><i class="${e(s)}"></i>${e(statuses[s])}</span>`;
// Preserve all minor units, including totals near Number.MAX_SAFE_INTEGER.
function money(v, currency = run.currency || 'USD') {
  const minor = BigInt(v);
  const whole = (minor / 100n).toLocaleString('en-US');
  const fraction = minor % 100n;
  return (
    { USD: '$', GBP: '£', EUR: '€' }[currency] +
    whole +
    (fraction ? '.' + String(fraction).padStart(2, '0') : '')
  );
}
function numberOrText(v) {
  return /^[0-9]+$/.test(v) ? BigInt(v).toLocaleString('en-US') : e(v);
}
const date = (v) =>
  new Date(v).toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
const rid = (n) => 'RUN-' + String(n).padStart(4, '0');
const link = (n) =>
  `<button class="link" data-run="${Number(n)}">${rid(n)}</button>`;
const table = (head, rows) =>
  `<div class="scroll"><table><thead><tr>${head.map((v) => '<th>' + v + '</th>').join('')}</tr></thead><tbody>${rows.join('')}</tbody></table></div>`;
let state,
  run,
  view = 'investigation',
  tab = 'checks',
  timer,
  busy = false;
$('header button.primary').innerHTML = icon('plus') + ' New run';
function metrics(r) {
  const diff = r.joined_cents - r.source_cents,
    max = Math.max(r.source_cents, r.joined_cents, 1);
  function card(name, k, n, caption, warn) {
    return `<div class="panel metric ${warn ? 'warn' : ''}"><div class="label">${icon(k)}${name}</div><b>${money(n)}</b><small>${caption}</small><svg class="bar" viewBox="0 0 100 6" preserveAspectRatio="none" aria-hidden="true"><rect width="${(100 * Math.abs(n)) / max}" height="6" fill="${warn ? '#eda62d' : '#199989'}"/></svg></div>`;
  }
  return (
    '<div class="metrics">' +
    card(
      'Source revenue',
      'db',
      r.source_cents,
      r.source_rows.toLocaleString() + ' source orders',
      false,
    ) +
    card(
      'Joined revenue',
      'bars',
      r.joined_cents,
      r.joined_rows.toLocaleString() + ' joined rows',
      false,
    ) +
    card(
      'Join gap',
      'delta',
      Math.abs(diff),
      diff
        ? (r.source_cents
            ? ((100 * Math.abs(diff)) / r.source_cents).toFixed(1) + '% '
            : '') + (diff > 0 ? 'above source' : 'below source')
        : 'Join totals match',
      !!diff,
    ) +
    '</div>'
  );
}
function joinImpact(report) {
  const impact = run.join_impact;
  if (report !== run.before || !impact?.unmatched || !impact.repeated) return '';
  const title = impact.omitted_cents === impact.extra_cents
    ? 'The totals match, but the orders do not'
    : 'The net gap hides errors in both directions';
  return `<div class="signal problem">
    <span class="mark">${icon('alert')}</span>
    <div class="description"><b>${title}</b>
    <small>Unmatched orders removed ${money(impact.omitted_cents)}. Repeated matches added ${money(impact.extra_cents)}.</small></div>
    <button class="link" data-tab="samples">See affected orders ${icon('arrow')}</button></div>`;
}
function evidence(r) {
  const checks = [...r.checks].sort(
      (a, b) => Number(a.passed) - Number(b.passed),
    ),
    fail = checks.filter((c) => !c.passed).length;
  const labels = {
    checks: 'Checks',
    control: 'Reference',
    samples: 'Samples',
    lineage: 'Lineage',
    ...(run.after ? { original: 'Original' } : {}),
  };
  let body;
  if (tab === 'control') body = referenceEvidence();
  else if (tab === 'lineage') {
    body = run.lineage
      .map(
        (a) =>
          `<div class="edge"><b>${e(a.source)}</b> ${icon('arrow')} <b>${e(a.target)}</b><small>${e(a.columns)}</small></div>`,
      )
      .join('');
  } else if (tab === 'samples') {
    const rows = run.before.samples;
    body =
      (run.after
        ? '<div class="pad">Flagged rows from the original batch</div>'
        : '') +
      (rows.length
        ? table(
            ['Order ID', 'Customer ID', 'Issue'],
            rows.map(
              (a) =>
                `<tr><td>${e(a.order_id)}</td><td><code>${e(JSON.stringify(a.customer_id))}</code></td><td>${e(a.issue)}</td></tr>`,
            ),
          )
        : '<div class="pad">No flagged row samples for this report.</div>');
  } else {
    body =
      `<div class="row pad"><h2>${tab === 'original' ? 'Original checks' : 'Quality checks'}</h2><small>${checks.length - fail} of ${checks.length} passed</small></div>` +
      table(
        ['Check', 'Expected', 'Actual', 'Result'],
        checks.map(
          (c) =>
            `<tr class="${c.passed ? '' : 'failrow'}"><td>${e(c.name)}</td><td>${numberOrText(c.expected)}</td><td>${numberOrText(c.actual)}</td><td><span class="badge ${c.passed ? '' : 'fail'}">${c.passed ? 'Pass' : 'Fail'}</span></td></tr>`,
        ),
      );
  }
  return (
    '<section class="panel"><div class="tabs">' +
    Object.entries(labels)
      .map(
        ([key, name]) =>
          `<button class="${tab === key ? 'active' : ''}" data-tab="${key}">${name} ${key === 'checks' && fail && tab !== 'original' ? '<span class="count">' + fail + '</span>' : ''}</button>`,
      )
      .join('') +
    '</div>' +
    body +
    '</section>'
  );
}
function signal() {
  const c = run.control,
    flagged = c?.provided && !c.verified;
  let title = 'Join checks only',
    detail =
      'No independent reference supplied. Source completeness is unverified.';
  if (c?.verified) {
    title = run.editable ? 'Repair matches reference' : 'Reference matched';
    detail = 'Orders and customers agree with the supplied control files.';
  } else if (flagged) {
    title = 'Reference mismatch';
    detail =
      c.issues?.[0] ||
      'The supplied source differs from the independent reference.';
    const amount = c.checks?.find((x) => x.name === 'Total in minor units');
    const sameCurrency = c.checks?.find((x) => x.name === 'Currency')?.passed;
    if (amount && !amount.passed && sameCurrency)
      detail =
        'Expected ' +
        money(amount.expected) +
        ' from the reference. Received ' +
        money(amount.actual) +
        '.';
  }
  return `<div class="signal ${flagged ? 'problem' : c?.verified ? '' : 'neutral'}">
 <span class="mark">${icon(flagged ? 'alert' : c?.verified ? 'check' : 'db')}</span>
 <div class="description"><b>${title}</b><small>${e(detail)}</small></div>
 ${run.quarantine_count ? `<a class="btn" href="/api/runs/${run.id}/quarantine">Quarantine CSV · ${Number(run.quarantine_count).toLocaleString()}</a>` : ''}
 <button class="link" data-tab="control">Review evidence ${icon('arrow')}</button></div>`;
}
function referenceEvidence() {
  const c = run.control;
  if (!c?.provided)
    return '<div class="pad"><h2>Independent reference missing</h2><p>Supply a separate, trusted copy of the orders and customer records in New run. A successful join alone cannot confirm that all expected orders arrived.</p></div>';
  const checks = c.checks || [],
    issues = c.issues || [];
  return (
    `<div class="row pad"><h2>Source verification</h2><small>${checks.filter((x) => x.passed).length} of ${checks.length} passed</small></div>` +
    (checks.length
      ? table(
          ['Check', 'Expected', 'Actual', 'Result'],
          checks.map(
            (x) =>
              `<tr class="${x.passed ? '' : 'failrow'}"><td>${e(x.name)}</td><td>${numberOrText(x.expected)}</td><td>${numberOrText(x.actual)}</td><td><span class="badge ${x.passed ? '' : 'fail'}">${x.passed ? 'Pass' : 'Fail'}</span></td></tr>`,
          ),
        )
      : '') +
    (issues.length
      ? '<div class="notes"><ul>' +
        issues.map((x) => `<li>${e(x)}</li>`).join('') +
        '</ul></div>'
      : '')
  );
}
function anomalies() {
  return (run.anomalies || [])
    .map(
      (a) =>
        `<div class="anomaly notes"><b>${e(a.name)}</b> <span class="badge fail">${e(a.severity)}</span><p>${e(a.detail)}</p></div>`,
    )
    .join('');
}
async function explain() {
  modal.classList.remove('upload');
  modal.innerHTML =
    '<h2 id="modal-title">Incident analysis</h2><p id="provider">Reviewing evidence…</p><p id="summary"></p><div class="actions"><button data-action="cancel">Close</button></div>';
  const provider = $('#provider'),
    summary = $('#summary');
  modal.showModal();
  try {
    const res = await fetch('/api/runs/' + run.id + '/analysis');
    const result = await res.json();
    if (!res.ok) throw Error(result.error || 'Analysis unavailable.');
    provider.textContent =
      (result.model || 'Local') + ' · Review against the run evidence.';
    summary.textContent = result.summary;
  } catch (err) {
    provider.textContent = 'Analysis unavailable';
    summary.textContent = err.message;
  }
}

function analysis() {
  const r = run.after || run.preview,
    done = ['passed', 'resolved'].includes(run.status);
  let body = `<div class="reason pad"><h2>${icon(run.status === 'passed' ? 'check' : 'investigation')}${run.status === 'passed' ? 'Validation summary' : 'Root cause'}</h2><p>${e(run.cause)}</p><button class="insight" data-action="explain">Incident analysis ${icon('arrow')}</button></div>${anomalies()}<div class="pad plan"><h2>${icon('plan')}${{ passed: 'Published output', resolved: 'Applied repair', open: 'Proposed repair', blocked: 'Source correction required', rejected: 'Rejected repair' }[run.status]}</h2><p>${e(run.plan)}</p><details><summary>View SQL</summary><pre>${e(run.sql)}</pre></details>`;
  if (r)
    body += `<div class="preview"><b>${run.after ? 'Verified replay' : 'Repair preview'}</b><div class="barlabel">Joined revenue <b>${money(r.joined_cents)}</b></div><div class="barlabel">Joined rows <b>${r.joined_rows.toLocaleString()}</b></div><div class="barlabel"><small>${icon('check')} All ${r.checks.length} checks passed</small></div></div>`;
  if (run.editable)
    body +=
      '<div class="actions"><button data-action="reject">Reject</button><button class="primary" data-action="approve">Approve &amp; replay</button></div>';
  if (done)
    body += `<div class="actions"><a class="btn primary" href="/api/runs/${run.id}/export">Download CSV</a></div>`;
  return '<section class="panel">' + body + '</div></section>';
}
function paint() {
  $('nav').innerHTML = Object.entries(views)
    .map(
      ([k, v]) =>
        `<button data-view="${k}" class="${view === k ? 'active' : ''}">${icon(k)}${v}</button>`,
    )
    .join('');
  $('#recent').innerHTML =
    '<div class="eyebrow">Recent runs</div>' +
    state.runs
      .slice(0, 6)
      .map(
        (a) =>
          `<button class="${a === run && view === 'investigation' ? 'active' : ''}" data-run="${a.id}"><i class="${e(a.status)}"></i><span class="run-label">${rid(a.id)}<span>${e(a.scenario === 'custom' ? a.dataset || 'CSV upload' : scenarios[a.scenario])}</span></span><small>${a.status === 'open' ? 'Open' : e(statuses[a.status])}</small></button>`,
      )
      .join('');
  $('#crumb').innerHTML = 'Workspace<span>/</span><b>' + views[view] + '</b>';
  const m = $('main');
  if (view === 'history') {
    m.innerHTML =
      '<h1>Run history</h1><div class="meta">Select a run to inspect its evidence.</div><div class="panel">' +
      table(
        ['Run', 'Input', 'Batch ID', 'Created', 'Status', 'Latest revenue'],
        state.runs.map(
          (a) =>
            `<tr><td>${link(a.id)}</td><td>${e(a.scenario === 'custom' ? a.dataset || 'CSV upload' : scenarios[a.scenario] || a.scenario)}</td><td>${e(a.batch_id || '—')}</td><td>${date(a.created_at)}</td><td>${badge(a.status)}</td><td>${money((a.after || a.before).joined_cents, a.currency || 'USD')}</td></tr>`,
        ),
      ) +
      '</div>';
  } else if (view === 'audit') {
    m.innerHTML =
      '<h1>Audit log</h1><div class="meta">Inspection, review and publication events in local time.</div><div class="panel">' +
      table(
        ['Run', 'Time', 'Action', 'Details'],
        state.events.map(
          (a) =>
            `<tr><td>${link(a.run_id)}</td><td>${date(a.at)}</td><td>${e(a.action)}</td><td>${e(a.detail)}</td></tr>`,
        ),
      ) +
      '</div>';
  } else if (!run)
    m.innerHTML =
      '<h1>No runs yet</h1><p>Choose New run to start an investigation.</p>';
  else {
    const report = tab === 'original' ? run.before : run.after || run.before;
    m.innerHTML = `<div class="heading"><h1>Revenue reconciliation</h1>${badge(run.status)}</div><div class="meta">${rid(run.id)} <code>${e(run.currency || 'USD')}</code> ${run.batch_id ? `<code>Batch ${e(run.batch_id)}</code>` : ''} <span>·</span> ${run.scenario === 'custom' ? e(run.dataset || 'CSV upload') : 'Demo / ' + e(scenarios[run.scenario])} <span>·</span> ${date(run.created_at)}${tab === 'original' ? ' · Original snapshot' : ''}</div>${metrics(report)}${joinImpact(report)}${signal()}<div class="grid">${evidence(report)}${analysis()}</div>`;
  }
}
const currencies = ['USD', 'GBP', 'EUR'];
function currencyField(id, label, optional = false) {
  return `<label>${label}<select id="${id}">${optional ? '<option value="">Same as source</option>' : ''}${currencies.map((k) => '<option>' + k + '</option>').join('')}</select></label>`;
}
function uploads(prefix = '') {
  const type = prefix ? 'Reference ' : '';
  return (
    '<div class="upload-pair">' +
    ['orders', 'customers']
      .map(
        (k) =>
          `<label>${type}${k === 'orders' ? 'Orders' : 'Customers'} CSV<input type="file" accept=".csv" id="${prefix + k}"><code>${k === 'orders' ? 'order_id,customer_id,amount_cents' : 'customer_id,region'}</code></label>`,
      )
      .join('') +
    '</div>'
  );
}
function createFields() {
  return `<label>Input<select id="scenario">${Object.entries(scenarios)
    .map(([k, v]) => '<option value="' + k + '">' + v + '</option>')
    .join('')}</select></label>
 <div id="files" hidden>
 <div id="fields"><label>Dataset<input type="text" id="dataset" maxlength="120" placeholder="orders"></label>${currencyField('currency', 'Source currency')}<label>Batch ID (optional)<input type="text" id="batch_id" placeholder="daily-2026-12-20"></label></div>
 ${uploads()}
 <details id="reference-fields"><summary>Independent reference files (optional)</summary>
 <p>Compare against a trusted source. Supply both files to detect missing or changed values.</p>
 ${uploads('reference_')}${currencyField('reference_currency', 'Reference currency', true)}</details>
 <p>Use non-sensitive UTF-8 files with headers. Amounts are in minor units. The local workspace retains your inputs.</p>
 </div><p id="demo">Inspect a synthetic batch of orders and customer records.</p>`;
}
async function customData(data) {
  data.currency = $('#currency').value;
  const dataset = $('#dataset').value.trim();
  if (dataset) data.dataset = dataset;
  const batch = $('#batch_id').value.trim();
  if (batch) data.batch_id = batch;
  const fields = ['orders', 'customers'];
  if (
    $('#reference_orders').files.length ||
    $('#reference_customers').files.length ||
    $('#reference_currency').value
  ) {
    fields.push('reference_orders', 'reference_customers');
    data.reference_currency = $('#reference_currency').value || data.currency;
  }
  for (const k of fields) {
    const f = $('#' + k).files[0];
    if (!f)
      throw Error(
        k.startsWith('reference_')
          ? 'Provide both independent reference files.'
          : 'Select both input CSV files.',
      );
    if (f.size > 100 * 1024 * 1024)
      throw Error('Each CSV must be 100 MiB or smaller.');
    try {
      data[k] = new TextDecoder('utf-8', { fatal: true }).decode(
        await f.arrayBuffer(),
      );
    } catch {
      throw Error('Upload readable UTF-8 CSV files.');
    }
  }
}

function show(action) {
  modal.classList.remove('upload');
  const create = action === 'new',
    yes = action === 'approve';
  const title = create ? 'New run' : yes ? 'Approve & replay' : 'Reject repair';
  modal.innerHTML = `<form><h2 id="modal-title">${title}</h2>${create ? createFields() : `<p>${rid(run.id)} · ${e(run.plan)}</p><p>${yes ? 'This will replay the original batch and publish a CSV only if the result matches the verified preview.' : 'This permanently closes this run without publishing a CSV.'}</p>`}<p id="error" role="alert"></p><div class="actions"><button type="button" data-action="cancel">Cancel</button><button class="primary">${create ? 'Run inspection' : yes ? 'Confirm approval' : 'Confirm rejection'}</button></div></form>`;
  if (create)
    $('#scenario').onchange = () => {
      $('#files').hidden = $('#scenario').value !== 'custom';
      $('#demo').hidden = !$('#files').hidden;
      modal.classList.toggle('upload', !$('#files').hidden);
    };
  modal.querySelector('form').onsubmit = async (ev) => {
    ev.preventDefault();
    if (busy) return;
    busy = true;
    modal.querySelectorAll('button').forEach((b) => (b.disabled = true));
    try {
      const data = create
        ? { scenario: $('#scenario').value }
        : { version: run.version };
      if (data.scenario === 'custom') await customData(data);
      const response = await load(
        create ? '/api/runs' : '/api/runs/' + run.id + '/' + action,
        data,
        create ? null : run.id,
      );
      modal.close();
      notice(
        create
          ? response.reused
            ? 'Existing batch found. Showing original run.'
            : 'Inspection complete.'
          : yes
            ? 'Replay verified. CSV ready.'
            : 'Repair rejected.',
      );
    } catch (err) {
      $('#error').textContent = err.message;
    } finally {
      busy = false;
      modal.querySelectorAll('button').forEach((b) => (b.disabled = false));
    }
  };
  modal.showModal();
}
function notice(msg) {
  const n = $('#notice');
  n.textContent = msg;
  n.hidden = false;
  clearTimeout(timer);
  timer = setTimeout(() => (n.hidden = true), 4000);
}
async function load(url = '/api/state', data, id) {
  const response = await fetch(
    url,
    data
      ? {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(data),
        }
      : {},
  );
  const result = await response.json();
  if (!response.ok) throw Error(result.error || 'Request failed.');
  state = result;
  select(result.run_id ?? id);
  return result;
}
function select(id) {
  run = state.runs.find((a) => a.id === id) || state.runs[0];
  view = 'investigation';
  tab = run?.control?.provided && !run.control.verified ? 'control' : 'checks';
  paint();
  window.scrollTo(0, 0);
}
$('#refresh').onclick = async (ev) => {
  const button = ev.currentTarget;
  button.disabled = true;
  try {
    const res = await fetch('/api/state');
    if (!res.ok) throw Error('Refresh failed.');
    const updated = await res.json();
    if (!modal.open) {
      state = updated;
      run = state.runs.find((a) => a.id === run?.id) || state.runs[0];
      paint();
      notice('Run history refreshed.');
    }
  } catch (err) {
    notice(err.message);
  } finally {
    button.disabled = false;
  }
};
modal.oncancel = (ev) => {
  if (busy) ev.preventDefault();
};
document.addEventListener('click', (ev) => {
  const b = ev.target.closest('button');
  if (!b || busy) return;
  const d = b.dataset;
  if (d.view) {
    view = d.view;
    paint();
    window.scrollTo(0, 0);
  }
  if (d.run) select(Number(d.run));
  if (d.tab) {
    tab = d.tab;
    paint();
    if (b.classList.contains('link'))
      $('.tabs').scrollIntoView({ block: 'nearest' });
  }
  if (d.action === 'explain') explain();
  else if (d.action === 'cancel') modal.close();
  else if (d.action) show(d.action);
});
load().catch((err) => {
  $('main').textContent = 'Unable to load runs. ' + err.message;
});
