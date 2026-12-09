/* DigitalRyze Partner Portal — browser code.
   The server (Flask) does every calculation and permission check; this file only renders
   the state it receives from /api/state and sends actions to /api/action/<name>. */
{
/* ---------- helpers ---------- */
const $ = s => document.querySelector(s);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const r2 = n => Math.round((+n || 0) * 100) / 100;
const inr = n => { n = r2(n); const a = Math.abs(n); return (n < 0 ? '−' : '') + '₹' + a.toLocaleString('en-IN', {minimumFractionDigits: a % 1 ? 2 : 0, maximumFractionDigits: 2}); };
const lakh = n => { n = +n || 0; const a = Math.abs(n); const t = (x, d) => x.toFixed(d).replace(/\.?0+$/, ''); const s = a >= 1e7 ? t(a/1e7, 2) + 'Cr' : a >= 1e5 ? t(a/1e5, 2) + 'L' : a >= 1e3 ? t(a/1e3, 1) + 'K' : String(Math.round(a)); return (n < 0 ? '−' : '') + '₹' + s; };
const pad = n => String(n).padStart(2, '0');
const today = () => { const d = new Date(); return `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())}`; };
const MN = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
const mLabel = m => m ? MN[+m.slice(5) - 1] + ' ' + m.slice(0, 4) : '—';
const addMonth = (m, k) => { let y = +m.slice(0, 4), mo = +m.slice(5) + k; while (mo > 12) { mo -= 12; y++; } while (mo < 1) { mo += 12; y--; } return `${y}-${pad(mo)}`; };
const fmtDate = d => { if (!d) return '—'; const [y, m, dd] = d.slice(0, 10).split('-'); return `${+dd} ${MN[m-1]} ${y}`; };
const fmtTs = t => { const d = new Date(t); return isNaN(d) ? '—' : d.toLocaleString('en-IN', {day:'numeric', month:'short', year:'numeric', hour:'2-digit', minute:'2-digit'}); };
const cap = s => s ? s[0].toUpperCase() + s.slice(1) : '';
const mask = s => s ? '•••• ' + String(s).slice(-4) : '—';
const PILL = {active:'ok',approved:'ok',paid:'ok',Paid:'ok',Approved:'info',pending:'warn','Pending approval':'warn',Provisional:'info',processing:'info',Processing:'info',suspended:'bad',rejected:'bad',failed:'bad',Failed:'bad',reversed:'bad',Reversed:'bad',inactive:'',refund:'bad','Awaiting payout':'warn',Unpaid:'warn','Partly paid':'info','Password reset requested':'warn'};
const resetReq = id => (S.resetRequests || []).find(r => r.role === 'affiliate' && r.affiliateId === id);
const adminResets = () => (S.resetRequests || []).filter(r => r.role === 'admin');
const pill = s => `<span class="pill ${PILL[s] ?? ''}">${esc(cap(String(s)))}</span>`;
const CSRF = document.querySelector('meta[name=csrf]').content;

/* labels for stacked tables on phones */
new MutationObserver(() => { for (const c of document.querySelectorAll('.stack td:not([data-l])')) { let i = 0, p = c; while (p = p.previousElementSibling) i += p.colSpan; c.dataset.l = c.closest('table').rows[0].cells[i]?.textContent || ''; } }).observe(document, {childList: true, subtree: true});

/* ---------- state from the server ---------- */
let S = null;
let view = {role: 'admin', tab: 'overview', month: null};
/* The current screen lives in the address (#tab=… or #as=<affiliate>&tab=…), so a refresh keeps it.
   A fresh sign-in opens the plain address, which always starts on the home screen. */
function readHash() {
  const h = new URLSearchParams(location.hash.slice(1));
  view.role = h.get('as') || 'admin';
  view.tab = h.get('tab') || 'overview';
}
function writeHash() {
  const h = new URLSearchParams();
  if (view.role !== 'admin' && isAdminUser()) h.set('as', view.role);
  if (view.tab !== 'overview') h.set('tab', view.tab);
  const next = h.toString() ? '#' + h : '';
  if (next !== location.hash) history.replaceState(null, '', location.pathname + location.search + next);
}
readHash();
addEventListener('hashchange', () => { readHash(); render(); });
const isAdminUser = () => S.me.role === 'admin';
const curMonth = () => S.curMonth;
const months = () => S.months;
const closedMonths = () => months().filter(m => m < curMonth());
const aff = id => S.affiliates.find(a => a.id === id);
const client = id => S.clients.find(c => c.id === id);
const clientsOf = a => S.clients.filter(c => c.affiliateId === a);
const pm = p => p.date.slice(0, 7);
const tierOf = (rev, tiers = S.settings.tiers) => { for (let i = 0; i < tiers.length; i++) { const t = tiers[i]; if (t.upto == null || rev <= t.upto) return {i, rate: t.rate}; } const i = tiers.length - 1; return {i, rate: tiers[i].rate}; };
const tierRange = (i, t = S.settings.tiers) => i === 0 ? `Up to ${lakh(t[0].upto)}` : t[i].upto == null ? `Above ${lakh(t[i-1].upto)}` : `${lakh(t[i-1].upto)} – ${lakh(t[i].upto)}`;
const blankCalc = (a, m) => ({a, m, rev: 0, rate: S.settings.tiers[0].rate, tier: 0, gross: 0, adj: 0, adjs: [], per: {}, st: null, cur: m === curMonth(), locked: false, final: 0, status: m === curMonth() ? 'Provisional' : 'No revenue', payStatus: '—', payout: null});
const calc = (a, m) => S.calcs[a + '|' + m] || blankCalc(a, m);
/* An affiliate's money: everything earned (the current month as it stands), what has been paid,
   and what is still owed. Payments settle the oldest months first, so each month is Paid, Partly paid
   or Unpaid. A payment counts in full, including any TDS withheld from it. */
function summary(a) {
  const rows = months().map(m => calc(a, m));
  const pos = S.payouts.filter(p => p.affiliateId === a);
  const sum = st => r2(pos.filter(p => st.includes(p.status)).reduce((s, p) => s + p.amount + (p.tds || 0), 0));
  const paid = sum(['paid']), sent = sum(['processing', 'paid']);
  let life = 0, rev = 0, left = paid;
  for (const c of rows) {
    rev += c.rev; life += c.final;
    const got = c.final > 0 ? Math.min(left, c.final) : 0; left = r2(left - got);
    c.paidPart = r2(got);
    c.pay = c.final <= 0 ? (c.final < 0 ? 'Adjustment' : '—') : got >= c.final - 0.005 ? 'Paid' : got > 0 ? 'Partly paid' : 'Unpaid';
  }
  life = r2(life);
  return {rows, life, paid, unpaid: r2(life - paid), due: r2(life - sent), rev: r2(rev), cur: rows[rows.length - 1]};
}
function businessDaysAfter(month, n) { const d = new Date(+month.slice(0, 4), +month.slice(5), 0); let k = 0; while (k < n) { d.setDate(d.getDate() + 1); const w = d.getDay(); if (w && w < 6) k++; } return `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())}`; }
function nextTier(rev) { const t = S.settings.tiers; const c = tierOf(rev); if (c.i >= t.length - 1) return null; return {need: r2(t[c.i].upto - rev + 1), rate: t[c.i+1].rate, at: t[c.i].upto}; }

/* ---------- server calls ---------- */
async function api(name, body = {}) {
  try {
    const r = await fetch('/api/action/' + name, {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': CSRF, 'X-Portal': document.body.dataset.portal}, body: JSON.stringify(body)});
    if (r.status === 401) { location.href = document.body.dataset.login || '/login'; return false; }
    const j = await r.json();
    if (!j.ok) { toast(j.error || 'Something went wrong.'); return false; }
    S = j.state; render(); if (j.message) toast(j.message); return j;
  } catch (e) { toast('Could not reach the server. Check your connection and try again.'); return false; }
}
async function loadState() {
  const r = await fetch('/api/state', {headers: {'X-Portal': document.body.dataset.portal}});
  if (r.status === 401) { location.href = document.body.dataset.login || '/login'; return; }
  S = await r.json();
  if (!isAdminUser()) view.role = S.me.affiliateId;
  render();
}

/* ---------- UI plumbing ---------- */
let toastT;
function toast(t) { clearTimeout(toastT); document.querySelectorAll('.toast').forEach(x => x.remove()); document.body.insertAdjacentHTML('beforeend', `<div class="toast" role="status">${esc(t)}</div>`); toastT = setTimeout(() => document.querySelectorAll('.toast').forEach(x => x.remove()), 4000); }
let onSubmit = null;
function modal(title, body, submitLabel, fn, wide) {
  onSubmit = fn;
  $('#ovl').innerHTML = `<div class="ov" data-act="closeBg"><form class="dlg" id="dlgForm" ${wide ? 'style="width:min(860px,100%)"' : ''}><div class="dlg-h"><h2>${esc(title)}</h2><button type="button" class="dlg-x" data-act="close" aria-label="Close">&times;</button></div>${body}<div class="act"><button type="button" class="btn" data-act="close">${fn ? 'Cancel' : 'Close'}</button>${fn ? `<button class="btn p" id="dlgOk">${esc(submitLabel)}</button>` : ''}</div></form></div>`;
  const f = $('#dlgForm');
  f.addEventListener('submit', async e => {
    e.preventDefault(); if (!onSubmit) return;
    const d = Object.fromEntries(new FormData(f)); d._all = new FormData(f);
    const btn = $('#dlgOk'); btn.disabled = true;
    const ok = await onSubmit(d);
    if (ok !== false) closeModal(); else if ($('#dlgOk')) $('#dlgOk').disabled = false;
  });
  f.querySelector('input:not([type=hidden]),select,textarea')?.focus();
}
/* Create a one-time password reset link for a partner or another admin, then show it to copy. */
function resetDialog(name, email, req, action, body) {
  modal(`Password reset link for ${name}`, `<p>${req ? `${esc(name)} asked to reset their password on ${fmtTs(req.at)}. ` : ''}This creates a one-time link where they choose a new password. It works for 24 hours. Once they save a new password, any older links stop working.</p>
    ${S.emailOn ? `<label class="row" style="gap:8px"><input type="checkbox" name="email" checked style="width:auto;min-height:0"> Email it to ${esc(email)}</label>` : `<p class="sub">Email isn't set up on this server, so you'll get the link to copy and send to ${esc(email)} yourself (email, WhatsApp, etc.).</p>`}`,
    'Create link', async f => { const j = await api(action, {...body, email: f.email === 'on'}); if (!j) return false;
      if (j.link) setTimeout(() => modal('Send this link to ' + name, `<p>Send this to <b>${esc(j.email)}</b>. It works once, for ${j.hours} hours.</p><div class="link"><code style="word-break:break-all">${esc(j.link)}</code><button type="button" class="btn p" data-act="copy" data-t="${esc(j.link)}">Copy link</button></div><p class="sub">For security, this link is shown only now. If it gets lost, create a new one.</p>`), 0);
      return true; });
}
function closeModal() { $('#ovl').innerHTML = ''; onSubmit = null; }
function exportCsv(name, rows) {
  const csv = rows.map(r => r.map(v => { v = String(v ?? ''); return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; }).join(',')).join('\n');
  const url = URL.createObjectURL(new Blob(['﻿' + csv], {type: 'text/csv;charset=utf-8'}));
  const a = document.createElement('a'); a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
async function copy(t) { try { await navigator.clipboard.writeText(t); toast('Copied to clipboard'); } catch { toast('Copy blocked — select the text and copy it manually'); } }

/* ---------- navigation ---------- */
const TABS = {
  admin: [['overview','Overview'],['affiliates','Affiliates'],['referrals','Referrals'],['revenue','Revenue'],['commissions','Commissions'],['payouts','Payouts'],['reports','Reports'],['audit','Audit log'],['settings','Settings']],
  aff: [['overview','Overview'],['clients','My referrals'],['earnings','My earnings'],['payouts','Payout history'],['tools','Referral tools'],['account','My account']]};
function render() {
  if (!S) return;
  if (!isAdminUser()) view.role = S.me.affiliateId;
  if (view.role !== 'admin' && !aff(view.role)) view.role = 'admin';
  const isA = view.role === 'admin';
  const tabs = TABS[isA ? 'admin' : 'aff']; if (!tabs.some(t => t[0] === view.tab)) view.tab = 'overview';
  writeHash();
  $('#portalName').textContent = isA ? 'Admin Console' : (isAdminUser() ? 'Previewing affiliate portal' : 'Affiliate Partner Portal');
  const sel = $('#roleSel');
  if (sel) { sel.innerHTML = `<option value="admin">Admin console</option><optgroup label="Affiliate portals">${S.affiliates.filter(a => a.status !== 'rejected').map(a => `<option value="${esc(a.id)}">${esc(a.name)}${a.status !== 'active' ? ' (' + esc(a.status) + ')' : ''}</option>`).join('')}</optgroup>`; sel.value = view.role; }
  const counts = isA ? {affiliates: S.affiliates.filter(a => a.status === 'pending').length, referrals: S.leads.filter(l => l.status === 'pending').length, commissions: S.affiliates.reduce((n, a) => n + closedMonths().filter(m => calc(a.id, m).status === 'Pending approval').length, 0)} : {};
  $('#tabs').innerHTML = tabs.map(([k, l]) => `<button role="tab" aria-selected="${k === view.tab}" data-act="tab" data-k="${k}">${l}${counts[k] ? `<span class="ct">${counts[k]}</span>` : ''}</button>`).join('');
  const fn = isA ? ADMIN[view.tab] : AFF[view.tab];
  const banner = (!isA && isAdminUser()) ? `<div class="flash row" style="justify-content:space-between;align-items:center"><span>You are previewing <b>${esc(aff(view.role).name)}</b>'s partner portal, exactly as they see it.</span><button class="btn p" data-act="exitPreview">Back to admin console</button></div>` : '';
  $('#view').innerHTML = banner + ((isA && !S.affiliates.length && view.tab === 'overview') ? emptyView() : fn(isA ? null : aff(view.role)));
  drawCharts();
}
function emptyView() { return `<div class="panel empty"><h2>No program data yet</h2><p>Add your first affiliate from the Affiliates tab, or load the sample program to explore every screen.</p><div class="row" style="justify-content:center"><button class="btn p" data-act="loadSample">Load sample data</button><button class="btn" data-act="tab" data-k="affiliates">Add an affiliate</button></div></div>`; }

/* ---------- charts ---------- */
let charts = []; const ro = new ResizeObserver(() => charts.forEach(c => c()));
function chartBox(id, data) { charts.push({id, data}); const two = data.some(d => d.r != null); return `${two ? '<div class="row sub" style="gap:16px;margin:0 0 6px"><span><i style="display:inline-block;width:10px;height:10px;border-radius:3px;background:var(--acc2);margin-right:6px"></i>Client revenue</span><span><i style="display:inline-block;width:10px;height:10px;border-radius:3px;background:var(--ok);margin-right:6px"></i>Commission earned</span></div>' : ''}<div class="fig"><svg id="${id}" role="img" aria-label="${two ? 'Monthly revenue and commission chart' : 'Monthly commission chart'}"></svg></div>`; }
function drawCharts() { const list = charts; charts = []; ro.disconnect(); for (const c of list) { const s = document.getElementById(c.id); if (!s) continue; const draw = () => bar(s, c.data); charts.push(draw); ro.observe(s); draw(); } }
function bar(s, data) {
  const W = s.clientWidth, H = s.clientHeight; if (!W) return; const narrow = W < 520;
  const pl = 8, pr = 8, pt = 26, pb = 46; const two = data.some(d => d.r != null); const max = Math.max(1, ...data.map(d => Math.max(d.v, d.r || 0))); const bw = (W - pl - pr) / data.length;
  let g = '';
  if (two) {
    const fs = narrow ? 10 : 12, ph = H - pt - pb;
    data.forEach((d, i) => {
      const w = bw * .32, x1 = pl + i * bw + bw * .16, x2 = x1 + w + bw * .04, cx = pl + i * bw + bw / 2;
      const h1 = Math.max(0, d.r || 0) / max * ph, h2 = Math.max(0, d.v) / max * ph, y1 = H - pb - h1, y2 = H - pb - h2;
      const st = d.prov ? 'fill-opacity=".45" stroke-dasharray="4 3" stroke-width="1.5"' : '';
      g += `<rect x="${x1}" y="${y1}" width="${w}" height="${h1}" rx="4" fill="var(--acc2)" ${d.prov ? st + ' stroke="var(--acc2)"' : ''}/>`;
      g += `<rect x="${x2}" y="${y2}" width="${w}" height="${h2}" rx="4" fill="var(--ok)" ${d.prov ? st + ' stroke="var(--ok)"' : ''}/>`;
      if (!narrow) g += `<text x="${x1 + w/2}" y="${y1 - 6}" text-anchor="middle" font-size="${fs}" font-weight="700" fill="currentColor">${esc(lakh(d.r || 0))}</text>`;
      g += `<text x="${x2 + w/2}" y="${y2 - 6}" text-anchor="middle" font-size="${fs}" font-weight="700" fill="var(--ok)">${esc(lakh(d.v))}</text>`;
      g += `<text x="${cx}" y="${H - pb + 18}" text-anchor="middle" font-size="12" fill="var(--mute)">${esc(d.l)}</text>`;
      if (!narrow && d.t) g += `<text x="${cx}" y="${H - pb + 34}" text-anchor="middle" font-size="11" fill="var(--mute)">${esc(d.t)}</text>`;
    });
    s.innerHTML = `<line x1="${pl}" x2="${W - pr}" y1="${H - pb}" y2="${H - pb}" stroke="var(--line)"/>${g}`;
    return;
  }
  data.forEach((d, i) => {
    const h = Math.max(0, d.v) / max * (H - pt - pb); const x = pl + i * bw + bw * .18, w = bw * .64, y = H - pb - h;
    g += `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="5" fill="${d.prov ? 'url(#hatch)' : 'var(--acc2)'}" ${d.prov ? 'stroke="var(--acc)" stroke-width="1.5"' : ''}/>`;
    g += `<text x="${x + w/2}" y="${y - 8}" text-anchor="middle" font-size="${narrow ? 11 : 13}" font-weight="700" fill="currentColor">${esc(lakh(d.v))}</text>`;
    g += `<text x="${x + w/2}" y="${H - pb + 18}" text-anchor="middle" font-size="12" fill="var(--mute)">${esc(d.l)}</text>`;
    if (!narrow && d.t) g += `<text x="${x + w/2}" y="${H - pb + 34}" text-anchor="middle" font-size="11" fill="var(--mute)">${esc(d.t)}</text>`;
  });
  s.innerHTML = `<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" fill="color-mix(in srgb,var(--acc) 18%,transparent)"/><line x1="0" y1="0" x2="0" y2="6" stroke="var(--acc)" stroke-width="2"/></pattern></defs><line x1="${pl}" x2="${W - pr}" y1="${H - pb}" y2="${H - pb}" stroke="var(--line)"/>${g}`;
}

/* ---------- shared bits ---------- */
function ladder(rev, tierI) { const t = S.settings.tiers; return `<div class="ladder">${t.map((x, i) => `<div class="rung ${i === tierI ? 'here' : ''}"><b>${x.rate}%</b><span>${tierRange(i)}<span class="sub"> monthly eligible revenue</span></span></div>`).join('')}</div>`; }
function monthSel(act, val, list, withAll) { return `<select data-chg="${act}" aria-label="Month">${withAll ? `<option value="">All months</option>` : ''}${list.slice().reverse().map(m => `<option value="${m}" ${m === val ? 'selected' : ''}>${mLabel(m)}${m === curMonth() ? ' (open)' : ''}</option>`).join('')}</select>`; }
const svcChecks = (sel = []) => `<div class="checks">${S.services.map(s => `<label><input type="checkbox" name="svc" value="${esc(s)}" ${sel.includes(s) ? 'checked' : ''}> ${esc(s)}</label>`).join('')}</div>`;
const payPill = c => `${pill(c.pay)}${c.pay === 'Partly paid' ? `<div class="sub">${inr(c.paidPart)} paid · ${inr(r2(c.final - c.paidPart))} unpaid</div>` : ''}`;
function stmtTable(rows) {
  if (!rows.length) return '<div class="empty">No statements yet.</div>';
  return `<div class="scroll"><table class="stack"><thead><tr><th>Month</th><th class="num">Eligible revenue</th><th>Tier</th><th class="num">Rate</th><th class="num">Gross</th><th class="num">Adjustments</th><th class="num">Final payable</th><th>Status</th></tr></thead><tbody>${rows.map(c => `<tr><td>${mLabel(c.m)}</td><td class="num">${inr(c.rev)}</td><td>Tier ${c.tier + 1}</td><td class="num">${c.rate}%</td><td class="num">${inr(c.gross)}</td><td class="num">${c.adj ? inr(c.adj) : '—'}${c.adjs.length ? `<div class="sub">${c.adjs.map(x => esc(x.reason)).join('; ')}</div>` : ''}</td><td class="num"><b>${inr(c.final)}</b></td><td>${payPill(c)}</td></tr>`).join('')}</tbody></table></div>`;
}

/* ================= AFFILIATE PORTAL ================= */
const AFF = {
overview(a) {
  const sm = summary(a.id), c = sm.cur, nt = nextTier(c.rev); const cl = clientsOf(a.id); const act = cl.filter(x => x.status === 'active').length;
  const last = sm.rows.slice(-6);
  const banner = a.status !== 'active' ? `<div class="panel" style="border-color:var(--warn)"><b>Your account is ${esc(a.status)}.</b> ${a.status === 'pending' ? 'The DigitalRyze team is reviewing your application. Your referral link activates once you are approved.' : 'New referrals are paused. Contact the DigitalRyze partner team.'}</div>` : '';
  return `${banner}<div class="head"><div><h1>${esc(a.name.split(' ')[0])}, your clients have paid ${lakh(c.rev)} so far in ${MN[+c.m.slice(5) - 1]}</h1><p>That puts you on the ${c.rate}% tier this month. Rates are set once the month closes, on the total eligible revenue from all your referred clients.</p></div></div>
  <div class="hero"><div class="now"><small>${mLabel(c.m)} · commission so far</small><div class="big">${inr(c.final)}</div><div>${inr(c.rev)} eligible revenue × ${c.rate}%</div>
    ${nt ? `<div class="prog" style="background:#24407f"><i style="width:${Math.min(100, Math.max(0, c.rev) / nt.at * 100)}%"></i></div><small>${lakh(nt.need)} more this month moves you to <b>${nt.rate}%</b> on the whole month</small>` : '<p><b>You are on the top tier.</b></p>'}
    <div class="meta"><div><small>Active clients</small><b>${act}</b></div><div><small>Next payout target</small><b>${fmtDate(businessDaysAfter(addMonth(c.m, -1), S.settings.payoutDays))}</b></div></div></div>
    <div class="panel" style="margin:0"><h3>Commission tiers · flat rate on the full month</h3>${ladder(c.rev, c.tier)}</div></div>
  <div class="kpis">
    <div class="kpi"><small>Lifetime commission</small><b>${lakh(sm.life)}</b><span>earned to date</span></div>
    <div class="kpi"><small>Approved, awaiting payout</small><b>${lakh(sm.unpaid)}</b><span>unpaid</span></div>
    <div class="kpi"><small>Paid to you</small><b>${lakh(sm.paid)}</b><span>to date</span></div>
    <div class="kpi"><small>Client revenue generated</small><b>${lakh(sm.rev)}</b><span>lifetime eligible</span></div>
    <div class="kpi"><small>Referred clients</small><b>${act} <span style="font-size:15px">active</span></b><span>${cl.length - act} inactive</span></div></div>
  <div class="grid g2"><div class="panel"><h3>Monthly revenue &amp; commission</h3><p class="sub" style="margin:0 0 6px">Last 6 months · faded bars = current month, still provisional</p>${chartBox('affChart', last.map(r => ({l: MN[+r.m.slice(5) - 1], v: r.final, r: r.rev, t: r.rate + '%', prov: r.cur})))}</div>
  <div class="panel"><h3>Your referral link</h3>${a.status === 'active' ? `<div class="link"><code>${esc(S.settings.baseUrl + a.code)}</code><button class="btn p" data-act="copy" data-t="${esc(S.settings.baseUrl + a.code)}">Copy link</button></div>` : '<p class="mute">Available once your account is active.</p>'}
    <h3 style="margin-top:18px">This month by client</h3>${perClient(a.id, c.m, 4)}<button class="btn g s" data-act="tab" data-k="clients">See all referrals →</button></div></div>
  ${recentBlocks(a, sm)}`;
},
clients(a) {
  const ms = months(); const m = view.month && ms.includes(view.month) ? view.month : curMonth(); const c = calc(a.id, m);
  const cs = view.cs || 'all';
  return `<div class="head"><div><h1>My referrals</h1><p>Every client attributed to you. Commission for each client is that client's eligible revenue × your tier rate for the month (${c.rate}% in ${mLabel(m)}). “To date” columns add up every month since the client was referred.</p></div><div class="row"><input type="text" placeholder="Search clients" value="${esc(view.cq || '')}" data-chg="cq" style="max-width:220px" aria-label="Search clients"><select data-chg="cs" aria-label="Client status">${['all','active','inactive'].map(x => `<option value="${x}" ${x === cs ? 'selected' : ''}>${x === 'all' ? 'All status' : cap(x)}</option>`).join('')}</select>${monthSel('month', m, ms)}</div></div>
  <div class="panel">${perClient(a.id, m, 0, {q: view.cq, status: cs})}</div>${leadsTable(S.leads.filter(l => l.affiliateId === a.id && l.status !== 'approved'), false)}`;
},
earnings(a) {
  const sm = summary(a.id); const ms = months(); const f = view.month && ms.includes(view.month) ? view.month : ''; const rows = sm.rows.filter(r => (!f || r.m === f) && (r.rev || r.adj || r.st)).reverse();
  return `<div class="head"><div><h1>My earnings</h1><p>One statement per calendar month. Payments are applied to your oldest unpaid month first; later corrections appear as adjustments in a following month.</p></div><div class="row">${monthSel('month', f, ms, true)}<button class="btn" data-act="expStmt" data-a="${esc(a.id)}">Export CSV</button></div></div>
  ${(() => { const mc = f && sm.rows.find(r => r.m === f); const k = mc ? {lab: mLabel(f) + ' commission', life: mc.final, unpaid: r2(Math.max(0, mc.final - mc.paidPart)), paid: mc.paidPart, note: 'this month only'} : {lab: 'Lifetime commission', life: sm.life, unpaid: sm.unpaid, paid: sm.paid, note: 'all months'};
    return `<div class="kpis"><div class="kpi"><small>${k.lab}</small><b>${inr(k.life)}</b><span>${k.note}</span></div><div class="kpi"><small>Approved, unpaid</small><b>${inr(k.unpaid)}</b><span>${k.note}</span></div><div class="kpi"><small>Paid</small><b>${inr(k.paid)}</b><span>${k.note}</span></div></div>`; })()}
  <div class="panel">${stmtTable(rows)}</div>`;
},
payouts(a) {
  const ps = S.payouts.filter(p => p.affiliateId === a.id).sort((x, y) => y.date.localeCompare(x.date)); const sm = summary(a.id);
  return `<div class="head"><div><h1>Payout history</h1><p>Payouts are made within ${S.settings.payoutDays} business days after month-end reconciliation and approval. Minimum payout ${inr(S.settings.minPayout)}; smaller amounts carry forward.</p></div></div>
  <div class="kpis"><div class="kpi"><small>Total paid</small><b>${inr(sm.paid)}</b></div><div class="kpi"><small>Approved, awaiting payout</small><b>${inr(sm.unpaid)}</b></div><div class="kpi"><small>Paid to</small><b style="font-size:18px">${esc(a.payoutMethod)}</b><span>${a.payoutMethod === 'UPI' ? esc(a.upi || 'not set') : mask(a.acct)}</span></div></div>
  <div class="panel">${payoutTable(ps, false)}</div>`;
},
tools(a) {
  const link = S.settings.baseUrl + a.code; const camp = view.camp || ''; const full = camp ? link + '&utm_campaign=' + encodeURIComponent(camp) : link; const off = a.status !== 'active' ? 'disabled' : '';
  return `<div class="head"><div><h1>Referral tools</h1><p>Share your link, or submit a lead directly so it's attributed to you before the client contacts us.</p></div></div>
  <div class="grid g2"><div class="panel"><h3>Your referral code: ${esc(a.code)}</h3>
    <label class="f">Campaign tag <span>(optional — e.g. linkedin-dec)</span><input type="text" value="${esc(camp)}" data-chg="camp" maxlength="40"></label>
    <div class="link"><code id="fullLink">${esc(full)}</code><button class="btn p" data-act="copy" data-t="${esc(full)}" ${off}>Copy link</button></div>
    <h3 style="margin-top:20px">How referrals work</h3><ol style="padding-left:20px;margin:8px 0"><li>Share your link or submit the lead here.</li><li>The DigitalRyze team confirms attribution, usually within 2 business days.</li><li>Once the client pays, you earn your monthly tier rate on their service fees — for as long as they stay a paying client.</li><li>GST, ad spend paid to Google/Meta and pass-through costs are excluded.</li><li>If two affiliates refer the same client, the first approved submission wins.</li></ol></div>
  <div class="panel"><h3>Submit a referral</h3><form id="leadForm">
    <div class="f2"><label class="f">Company name<input type="text" name="company" required maxlength="80"></label><label class="f">Contact person<input type="text" name="contact" required maxlength="60"></label>
    <label class="f">Email<input type="email" name="email" maxlength="80"></label><label class="f">Phone<input type="tel" name="phone" maxlength="20"></label></div>
    <div class="f">Services they need${svcChecks()}</div>
    <label class="f">Notes<textarea name="notes" rows="3" maxlength="400"></textarea></label>
    <button class="btn p" ${off}>Submit referral</button></form></div></div>
  ${leadsTable(S.leads.filter(l => l.affiliateId === a.id), false)}`;
},
account(a) {
  return `<div class="head"><div><h1>My account</h1><p>Payout details are visible only to you and the DigitalRyze finance team. Revenue, rates and payout status can only be changed by DigitalRyze.</p></div></div>
  <div class="grid g2"><form class="panel" id="acctForm"><h3>Profile and payout details</h3>
    <div class="f2"><label class="f">Full name<input type="text" name="name" value="${esc(a.name)}" required maxlength="60"></label><label class="f">Email <span>(your sign-in)</span><input type="email" name="email" value="${esc(a.email)}" required></label>
    <label class="f">Phone<input type="tel" name="phone" value="${esc(a.phone)}"></label><label class="f">Payout method<select name="payoutMethod">${['UPI','Bank transfer'].map(x => `<option ${x === a.payoutMethod ? 'selected' : ''}>${x}</option>`).join('')}</select></label>
    <label class="f">UPI ID<input type="text" name="upi" value="${esc(a.upi)}" placeholder="name@bank"></label><label class="f">Bank name<input type="text" name="bankName" value="${esc(a.bankName)}"></label>
    <label class="f">Account number <span>${a.acct ? '(saved: ' + mask(a.acct) + ')' : ''}</span><input type="text" name="acct" placeholder="${a.acct ? 'Leave blank to keep' : ''}" inputmode="numeric"></label><label class="f">IFSC<input type="text" name="ifsc" value="${esc(a.ifsc)}"></label>
    <label class="f">PAN<input type="text" name="pan" value="${esc(a.pan)}" maxlength="10"></label><label class="f">GSTIN <span>(if registered)</span><input type="text" name="gstin" value="${esc(a.gstin)}" maxlength="15"></label>
    <label class="f">New password <span>(optional)</span><input type="password" name="password" minlength="8" autocomplete="new-password"></label><label class="f">Confirm new password<input type="password" name="confirm" autocomplete="new-password"></label></div>
    <button class="btn p">Save details</button><p class="note">TDS may be deducted from payouts as required by law.</p></form>
  <div class="panel"><h3>Program terms in brief</h3>${ladder(-1, -1)}<ul style="padding-left:20px"><li>Lifetime recurring commission while your referred clients keep paying.</li><li>One flat rate per month, set by total eligible revenue across all your clients.</li><li>Calculated on service fees actually received — excluding GST, ad spend, pass-through costs and refunds.</li><li>Monthly statements, reviewed and paid within ${S.settings.payoutDays} business days of approval.</li></ul><p class="sub">Referral code ${esc(a.code)} · Partner since ${fmtDate(a.joined)}</p></div></div>`;
}};
/* A client's eligible revenue and commission over every month so far (each month at that month's rate). */
function clientToDate(a, id) { let rev = 0, com = 0; for (const m of months()) { const c = calc(a, m); const v = c.per[id] || 0; rev += v; com += v * c.rate / 100; } return {rev: r2(rev), com: r2(com)}; }
function perClient(a, m, limit, f = {}) {
  const c = calc(a, m); const all = clientsOf(a); const q = (f.q || '').trim().toLowerCase();
  let cl = all.filter(x => (!f.status || f.status === 'all' || x.status === f.status) && (!q || (x.name + ' ' + x.services.join(' ')).toLowerCase().includes(q)))
    .map(x => ({x, rev: c.per[x.id] || 0, td: limit ? null : clientToDate(a, x.id)})).sort((p, r) => r.rev - p.rev || (r.td?.rev || 0) - (p.td?.rev || 0));
  if (limit) cl = cl.filter(r => r.rev).slice(0, limit);
  if (!cl.length) return `<div class="empty">${all.length && !limit ? 'No clients match this search.' : 'No client revenue recorded for this month yet.'}</div>`;
  const tot = c.live ?? c.rev; const filtered = cl.length !== all.length;
  const rows = cl.map(({x, rev, td}) => `<tr><td><b>${esc(x.name)}</b></td>${limit ? '' : `<td>${esc(x.services.join(', '))}</td><td>${fmtDate(x.referred)}</td><td>${pill(x.status)}</td><td>${pill(x.attribution)}</td>`}<td class="num">${inr(rev)}</td><td class="num">${inr(rev * c.rate / 100)}</td>${limit ? '' : `<td class="num">${inr(td.rev)}</td><td class="num">${inr(td.com)}</td>`}</tr>`).join('');
  const sumTd = k => inr(cl.reduce((s, r) => s + r.td[k], 0));
  return `<div class="scroll"><table class="stack"><thead><tr><th>Client</th>${limit ? '' : '<th>Services</th><th>Referred</th><th>Status</th><th>Attribution</th>'}<th class="num">${limit ? 'Eligible revenue' : mLabel(m) + ' revenue'}</th><th class="num">${limit ? 'Your commission' : mLabel(m) + ' commission'}</th>${limit ? '' : '<th class="num">Revenue to date</th><th class="num">Commission to date</th>'}</tr></thead><tbody>${rows}</tbody>${limit ? '' : `<tfoot><tr><td colspan="5">${filtered ? 'Shown clients' : 'Total'} · ${mLabel(m)} at ${c.rate}%</td><td class="num">${inr(filtered ? cl.reduce((s, r) => s + r.rev, 0) : tot)}</td><td class="num">${inr((filtered ? cl.reduce((s, r) => s + r.rev, 0) : tot) * c.rate / 100)}</td><td class="num">${sumTd('rev')}</td><td class="num">${sumTd('com')}</td></tr></tfoot>`}</table></div>${limit ? '' : '<p class="note">Commission to date is calculated client by client at each month\'s tier rate and includes the current month\'s provisional amount. Adjustments are applied to the monthly statement, not to individual clients — see My earnings for payable totals.</p>'}`;
}
/* Partner overview: last few monthly statements and payouts, as in the earnings and payout tabs. */
function recentBlocks(a, sm) {
  const st = sm.rows.filter(r => r.rev || r.adj || r.st).slice(-5).reverse();
  const ps = S.payouts.filter(p => p.affiliateId === a.id).sort((x, y) => y.date.localeCompare(x.date)).slice(0, 5);
  const head = (t, k) => `<div class="row" style="justify-content:space-between"><h3>${t}</h3><button class="btn g s" data-act="tab" data-k="${k}">View all →</button></div>`;
  return `<div class="grid g2"><div class="panel">${head('Recent earnings', 'earnings')}${st.length ? `<div class="scroll"><table class="stack"><thead><tr><th>Month</th><th class="num">Client revenue</th><th class="num">Rate</th><th class="num">Commission</th><th>Status</th></tr></thead><tbody>${st.map(c => `<tr><td>${mLabel(c.m)}</td><td class="num">${inr(c.rev)}</td><td class="num">${c.rate}%</td><td class="num"><b>${inr(c.final)}</b></td><td>${payPill(c)}</td></tr>`).join('')}</tbody></table></div>` : '<div class="empty">No statements yet.</div>'}</div>
  <div class="panel">${head('Payout history', 'payouts')}${ps.length ? `<div class="scroll"><table class="stack"><thead><tr><th>Payout date</th><th class="num">Amount</th><th>Method</th><th>Reference</th><th>Status</th></tr></thead><tbody>${ps.map(p => `<tr><td>${fmtDate(p.date)}</td><td class="num"><b>${inr(p.amount)}</b></td><td>${esc(p.method)}</td><td>${esc(p.ref || '—')}</td><td>${pill(p.status)}</td></tr>`).join('')}</tbody></table></div>` : '<div class="empty">No payouts yet.</div>'}</div></div>`;
}
function leadsTable(ls, admin) {
  if (!ls.length) return admin ? '<div class="panel empty">No referral submissions waiting.</div>' : '';
  return `<div class="panel"><h3>${admin ? 'Referral submissions' : 'Your submitted referrals'}</h3><div class="scroll"><table class="stack"><thead><tr><th>Company</th>${admin ? '<th>Affiliate</th>' : ''}<th>Contact</th><th>Services</th><th>Submitted</th><th>Status</th>${admin ? '<th></th>' : ''}</tr></thead><tbody>${ls.map(l => `<tr><td><b>${esc(l.company)}</b>${l.notes ? `<div class="sub">${esc(l.notes)}</div>` : ''}${l.dupOf ? `<div class="sub" style="color:var(--bad)">Possible duplicate of ${esc(l.dupOf)}</div>` : ''}${l.reason ? `<div class="sub">${esc(l.reason)}</div>` : ''}</td>${admin ? `<td>${esc(aff(l.affiliateId)?.name)}</td>` : ''}<td>${esc(l.contact)}<div class="sub">${esc(l.email)} ${esc(l.phone)}</div></td><td>${esc((l.services || []).join(', '))}</td><td>${fmtDate(l.submitted)}</td><td>${pill(l.status)}</td>${admin ? `<td>${l.status === 'pending' ? `<div class="row"><button class="btn s p" data-act="leadOk" data-id="${esc(l.id)}">Approve</button><button class="btn s" data-act="leadNo" data-id="${esc(l.id)}">Reject</button></div>` : ''}</td>` : ''}</tr>`).join('')}</tbody></table></div></div>`;
}
function payoutTable(ps, admin) {
  if (!ps.length) return '<div class="empty">No payouts yet.</div>';
  return `<div class="scroll"><table class="stack"><thead><tr><th>Payout period</th>${admin ? '<th>Affiliate</th>' : ''}<th class="num">Amount</th><th>Date</th><th>Method</th><th>Transaction ref</th><th>Status</th>${admin ? '<th></th>' : ''}</tr></thead><tbody>${ps.map(p => `<tr><td>${esc(p.periods.map(mLabel).join(', '))}</td>${admin ? `<td>${esc(aff(p.affiliateId)?.name)}</td>` : ''}<td class="num"><b>${inr(p.amount)}</b>${p.tds ? `<div class="sub">TDS ${inr(p.tds)} withheld</div>` : ''}</td><td>${fmtDate(p.date)}</td><td>${esc(p.method)}</td><td>${esc(p.ref || '—')}</td><td>${pill(p.status)}</td>${admin ? `<td><div class="row">${p.status === 'processing' ? `<button class="btn s p" data-act="poPaid" data-id="${esc(p.id)}">Mark paid</button><button class="btn s" data-act="poFail" data-id="${esc(p.id)}">Failed</button>` : p.status === 'paid' ? `<button class="btn s" data-act="poRev" data-id="${esc(p.id)}">Reverse</button>` : ''}</div></td>` : ''}</tr>`).join('')}</tbody></table></div>`;
}

/* ================= ADMIN CONSOLE ================= */
const attention = (n, label, k, btn = 'Review', last) => `<div class="row" style="justify-content:space-between;${last ? '' : 'border-bottom:1px solid var(--line);'}padding:10px 0"><span>${n}</span><button class="btn s" data-act="tab" data-k="${k}">${btn}</button></div>`;
const ADMIN = {
overview() {
  const cm = curMonth(), lm = addMonth(cm, -1); const act = S.affiliates.filter(a => a.status === 'active');
  const cur = act.map(a => calc(a.id, cm)), last = S.affiliates.map(a => calc(a.id, lm));
  let due = 0; for (const a of S.affiliates) { const s = summary(a.id); due += s.unpaid; }
  const pendApps = S.affiliates.filter(a => a.status === 'pending').length, pendLeads = S.leads.filter(l => l.status === 'pending').length, pendSt = S.affiliates.reduce((n, a) => n + closedMonths().filter(m => calc(a.id, m).status === 'Pending approval').length, 0);
  const prog = months().slice(-6).map(m => { let v = 0, r = 0; for (const a of S.affiliates) { const c = calc(a.id, m); v += c.final; r += c.rev; } return {l: MN[+m.slice(5) - 1], v: r2(v), r: r2(r), t: r ? (v / r * 100).toFixed(1) + '%' : '', prov: m === cm}; });
  const lastRev = r2(last.reduce((s, c) => s + c.rev, 0)), lastCom = r2(last.reduce((s, c) => s + c.final, 0));
  const pl = (n, w) => `<b>${n}</b> ${w}${n === 1 ? '' : 's'}`;
  return `<div class="head"><div><h1>${lakh(lastRev)} in referred revenue last month, ${lakh(lastCom)} in commission</h1><p>${mLabel(lm)} commission is ${lastRev ? ((lastCom / lastRev * 100).toFixed(1) + '% of referred revenue') : '—'}. ${pendSt ? `${pendSt} statement${pendSt > 1 ? 's' : ''} still need approval before payout.` : 'All closed statements are approved.'}</p></div></div>
  <div class="kpis"><div class="kpi"><small>Affiliates</small><b>${act.length} <span style="font-size:15px">active</span></b><span>${pendApps} pending application${pendApps === 1 ? '' : 's'}</span></div>
  <div class="kpi"><small>Active referred clients</small><b>${S.clients.filter(c => c.status === 'active').length}</b><span>${S.clients.length} total</span></div>
  <div class="kpi"><small>${MN[+cm.slice(5) - 1]} revenue so far</small><b>${lakh(cur.reduce((s, c) => s + c.rev, 0))}</b><span>provisional</span></div>
  <div class="kpi"><small>Commission due</small><b>${lakh(due)}</b><span>pending + approved, unpaid</span></div></div>
  <div class="grid g2"><div class="panel"><h3>Referred revenue &amp; commission by month</h3><p class="sub" style="margin:0 0 6px">All affiliates · % = commission as a share of revenue · faded bars = current month, provisional</p>${chartBox('admChart', prog)}</div>
  <div class="panel"><h3>Needs your attention</h3>${adminResets().map(r => `<div class="row" style="justify-content:space-between;border-bottom:1px solid var(--line);padding:10px 0"><span>Admin <b>${esc(r.email)}</b> asked for a password reset</span><button class="btn s" data-act="resetAdmin" data-id="${esc(r.userId)}">Send link</button></div>`).join('')}${S.resetRequests.some(r => r.role === 'affiliate') ? attention(pl(S.resetRequests.filter(r => r.role === 'affiliate').length, 'partner password reset request'), '', 'affiliates', 'Send link') : ''}${attention(pl(pendApps, 'affiliate application'), '', 'affiliates')}${attention(pl(pendLeads, 'referral submission'), '', 'referrals')}${attention(pl(pendSt, 'statement') + ' to approve', '', 'commissions')}${attention(`${mLabel(lm)} payouts due by <b>${fmtDate(businessDaysAfter(lm, S.settings.payoutDays))}</b>`, '', 'payouts', 'Payouts', true)}</div></div>
  <div class="panel"><h3>Affiliates this month (provisional)</h3>${affTable(cm)}</div>`;
},
affiliates() {
  const f = view.af || 'all'; const list = S.affiliates.filter(a => f === 'all' || a.status === f);
  return `<div class="head"><div><h1>Affiliates</h1><p>Add, edit, approve, suspend or reactivate affiliates, and open any affiliate's full performance.</p></div><div class="row"><select data-chg="af" aria-label="Status filter">${['all','active','pending','suspended','rejected'].map(x => `<option value="${x}" ${x === f ? 'selected' : ''}>${cap(x)}</option>`).join('')}</select><button class="btn p" data-act="addAff">Add affiliate</button></div></div>
  <div class="panel"><div class="scroll"><table class="stack"><thead><tr><th>Affiliate</th><th>Code</th><th>Status</th><th>Joined</th><th class="num">Clients</th><th class="num">Lifetime revenue</th><th class="num">Lifetime commission</th><th></th></tr></thead><tbody>${list.map(a => { const s = summary(a.id); const id = esc(a.id); return `<tr><td><button class="btn g s" style="padding:0;min-height:0" data-act="affDetail" data-id="${id}"><b>${esc(a.name)}</b></button><div class="sub">${esc(a.email)}</div>${a.note ? `<div class="sub">${esc(a.note)}</div>` : ''}${resetReq(a.id) ? `<div style="margin-top:4px">${pill('Password reset requested')}</div>` : ''}</td><td>${esc(a.code)}</td><td>${pill(a.status)}</td><td>${fmtDate(a.joined)}</td><td class="num">${clientsOf(a.id).length}</td><td class="num">${inr(s.rev)}</td><td class="num">${inr(s.life)}</td><td><div class="row">${a.status === 'pending' ? `<button class="btn s p" data-act="affSet" data-id="${id}" data-s="active">Approve</button><button class="btn s" data-act="affSet" data-id="${id}" data-s="rejected">Reject</button>` : a.status === 'active' ? `<button class="btn s" data-act="affSet" data-id="${id}" data-s="suspended">Suspend</button>` : `<button class="btn s" data-act="affSet" data-id="${id}" data-s="active">Reactivate</button>`}<button class="btn s" data-act="editAff" data-id="${id}">Edit</button>${a.status !== 'rejected' ? `<button class="btn s ${resetReq(a.id) ? 'p' : ''}" data-act="resetLink" data-id="${id}">Reset link</button>` : ''}<button class="btn s" data-act="viewAs" data-id="${id}">Open portal</button></div></td></tr>`; }).join('') || '<tr><td colspan="8" class="empty">No affiliates with this status.</td></tr>'}</tbody></table></div></div>`;
},
referrals() {
  return `<div class="head"><div><h1>Referrals and attribution</h1><p>Approve submitted leads, assign clients to affiliates and track every attribution change.</p></div><button class="btn p" data-act="addClient">Add client</button></div>
  ${leadsTable(S.leads.filter(l => l.status === 'pending'), true)}
  <div class="panel"><h3>Referred clients</h3><div class="scroll"><table class="stack"><thead><tr><th>Client</th><th>Affiliate</th><th>Services</th><th>Referred</th><th>Status</th><th class="num">Lifetime eligible revenue</th><th></th></tr></thead><tbody>${S.clients.map(c => { const rev = r2(S.payments.filter(p => p.clientId === c.id).reduce((s, p) => s + p.eligible, 0)); return `<tr><td><b>${esc(c.name)}</b></td><td>${esc(aff(c.affiliateId)?.name || 'Unassigned')}</td><td>${esc(c.services.join(', '))}</td><td>${fmtDate(c.referred)}</td><td>${pill(c.status)}</td><td class="num">${inr(rev)}</td><td><div class="row"><button class="btn s" data-act="reassign" data-id="${esc(c.id)}">Reassign</button><button class="btn s" data-act="clientToggle" data-id="${esc(c.id)}">${c.status === 'active' ? 'Mark inactive' : 'Reactivate'}</button></div></td></tr>`; }).join('') || '<tr><td colspan="7" class="empty">No clients yet.</td></tr>'}</tbody></table></div></div>`;
},
revenue() {
  const ms = months(), all = view.month === 'all', m = all ? null : view.month && ms.includes(view.month) ? view.month : curMonth();
  const fa = S.affiliates.some(a => a.id === view.raf) ? view.raf : '';
  const cls = S.clients.filter(c => !fa || c.affiliateId === fa).sort((a, b) => a.name.localeCompare(b.name));
  const fc = view.rcl = cls.some(c => c.id === view.rcl) ? view.rcl : '';
  const ps = S.payments.filter(p => (all || pm(p) === m) && (!fc || p.clientId === fc) && (!fa || client(p.clientId)?.affiliateId === fa)).sort((a, b) => b.date.localeCompare(a.date) || String(b.id).localeCompare(String(a.id)));
  const tot = k => r2(ps.reduce((s, p) => s + (+p[k] || 0), 0));
  const per = 10, pages = Math.max(1, Math.ceil(ps.length / per)), pg = view.rp = Math.min(Math.max(1, view.rp || 1), pages), shown = ps.slice((pg - 1) * per, pg * per);
  const filt = `<select data-chg="raf" aria-label="Filter by affiliate"><option value="">All affiliates</option>${S.affiliates.slice().sort((a, b) => a.name.localeCompare(b.name)).map(a => `<option value="${esc(a.id)}" ${a.id === fa ? 'selected' : ''}>${esc(a.name)}</option>`).join('')}</select><select data-chg="rcl" aria-label="Filter by client"><option value="">All clients</option>${cls.map(c => `<option value="${esc(c.id)}" ${c.id === fc ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</select>${fa || fc ? '<button class="btn s" data-act="revClear">Clear filters</button>' : ''}`;
  const scope = [fa && aff(fa)?.name, fc && client(fc)?.name].filter(Boolean).map(esc).join(' · ');
  const sel = `<select data-chg="month" aria-label="Month"><option value="all" ${all ? 'selected' : ''}>All months</option>${ms.slice().reverse().map(x => `<option value="${x}" ${x === m ? 'selected' : ''}>${mLabel(x)}${x === curMonth() ? ' (open)' : ''}</option>`).join('')}</select>`;
  const pager = ps.length > per ? `<div class="row" style="justify-content:space-between;margin-top:12px"><span class="sub">Showing ${(pg - 1) * per + 1}–${(pg - 1) * per + shown.length} of ${ps.length} payments</span><div class="row" style="gap:6px"><button class="btn s" data-act="revPage" data-p="${pg - 1}" ${pg === 1 ? 'disabled' : ''}>‹ Previous</button><span class="sub">Page ${pg} of ${pages}</span><button class="btn s" data-act="revPage" data-p="${pg + 1}" ${pg === pages ? 'disabled' : ''}>Next ›</button></div></div>` : '';
  return `<div class="head"><div><h1>Client revenue${all ? ' · All months' : ''}</h1><p>Record payments actually received. Only eligible service fees count: GST, ad spend and pass-through costs are taken out, and refunds reduce the month they are recorded in.</p></div><div class="row">${sel}<button class="btn" data-act="importPay">Import CSV</button><button class="btn p" data-act="addPay">Record payment</button></div></div>
  <div class="row" style="margin-bottom:16px"><span class="sub">Filter</span>${filt}</div>
  <div class="kpis"><div class="kpi"><small>Received (gross)</small><b>${lakh(tot('received'))}</b></div><div class="kpi"><small>GST</small><b>${lakh(tot('gst'))}</b></div><div class="kpi"><small>Ad spend + pass-through</small><b>${lakh(tot('adSpend') + tot('passThrough'))}</b></div><div class="kpi"><small>Eligible revenue</small><b style="color:var(--acc)">${lakh(tot('eligible'))}</b></div></div>
  <div class="panel"><div class="scroll"><table class="stack"><thead><tr><th>Date</th><th>Client</th><th>Affiliate</th><th>Ref</th><th class="num">Received</th><th class="num">GST</th><th class="num">Ad spend</th><th class="num">Eligible</th><th></th></tr></thead><tbody>${shown.map(p => { const c = client(p.clientId); return `<tr><td data-l="Date">${fmtDate(p.date)}</td><td data-l="Client"><b>${esc(c?.name)}</b>${p.type === 'refund' ? ' ' + pill('refund') : ''}${p.note ? `<div class="sub">${esc(p.note)}</div>` : ''}</td><td data-l="Affiliate">${esc(aff(c?.affiliateId)?.name)}</td><td data-l="Ref">${esc(p.ref)}</td><td class="num" data-l="Received">${inr(p.received)}</td><td class="num" data-l="GST">${inr(p.gst)}</td><td class="num" data-l="Ad spend">${inr(+p.adSpend + +p.passThrough)}</td><td class="num" data-l="Eligible"><b>${inr(p.eligible)}</b></td><td><div class="row" style="gap:6px;flex-wrap:nowrap"><button class="btn s" data-act="editPay" data-id="${esc(p.id)}">Edit</button><button class="btn s" data-act="delPay" data-id="${esc(p.id)}">Remove</button></div></td></tr>`; }).join('') || `<tr><td colspan="9" class="empty">No payments ${fa || fc ? 'match these filters' : 'recorded' + (all ? ' yet' : ' for this month')}.</td></tr>`}</tbody>${ps.length ? `<tfoot><tr><td colspan="4">Total${all ? ' · all months' : ' · ' + mLabel(m)}${scope ? ' · ' + scope : ''} (${ps.length} payment${ps.length === 1 ? '' : 's'})</td><td class="num">${inr(tot('received'))}</td><td class="num">${inr(tot('gst'))}</td><td class="num">${inr(r2(tot('adSpend') + tot('passThrough')))}</td><td class="num">${inr(tot('eligible'))}</td><td></td></tr></tfoot>` : ''}</table></div>${pager}</div>`;
},
commissions() {
  const ms = months(); const m = view.month && ms.includes(view.month) ? view.month : (closedMonths().slice(-1)[0] || curMonth());
  const rows = S.affiliates.filter(a => a.status !== 'rejected').map(a => ({a, c: calc(a.id, m)})).filter(r => r.c.rev || r.c.adj || r.c.st);
  const open = m === curMonth(); const pend = rows.filter(r => r.c.status === 'Pending approval');
  const sum = k => inr(rows.reduce((s, r) => s + r.c[k], 0));
  return `<div class="head"><div><h1>Commission statements · ${mLabel(m)}</h1><p>${open ? 'This month is still open — figures are provisional and cannot be approved until it closes.' : "Review each affiliate's calculation, add adjustments with a reason, then approve. Approval locks the statement."}</p></div><div class="row">${monthSel('month', m, ms)}${!open && pend.length ? `<button class="btn p" data-act="approveAll" data-m="${m}">Approve all (${pend.length})</button>` : ''}</div></div>
  <div class="panel"><div class="scroll"><table class="stack"><thead><tr><th>Affiliate</th><th class="num">Eligible revenue</th><th>Tier</th><th class="num">Gross</th><th class="num">Adjustments</th><th class="num">Final</th><th>Status</th><th></th></tr></thead><tbody>${rows.map(({a, c}) => { const n = Object.keys(c.per).length; const ids = `data-a="${esc(a.id)}" data-m="${m}"`; return `<tr><td><b>${esc(a.name)}</b><div class="sub">${n} paying client${n === 1 ? '' : 's'}</div>${c.drift ? `<div class="sub" style="color:var(--warn)">Revenue changed after approval (now ${inr(c.live)}). Add an adjustment in a later month.</div>` : ''}</td><td class="num">${inr(c.rev)}</td><td>${c.rate}% <span class="sub">${tierRange(c.tier)}</span></td><td class="num">${inr(c.gross)}</td><td class="num">${c.adj ? inr(c.adj) : '—'}${c.adjs.map(x => `<div class="sub">${esc(x.reason)}</div>`).join('')}</td><td class="num"><b>${inr(c.final)}</b></td><td>${pill(c.status)}${c.locked ? `<div class="sub">${pill(c.payStatus)}</div>` : ''}</td><td><div class="row">${!c.locked && !open ? `<button class="btn s" data-act="adjust" ${ids}>Adjust</button><button class="btn s p" data-act="approve" ${ids}>Approve</button>` : ''}${c.status === 'Approved' && !c.payout ? `<button class="btn s" data-act="unapprove" ${ids}>Reopen</button>` : ''}</div></td></tr>`; }).join('') || '<tr><td colspan="8" class="empty">No commissionable revenue this month.</td></tr>'}</tbody>
  ${rows.length ? `<tfoot><tr><td>Total</td><td class="num">${sum('rev')}</td><td></td><td class="num">${sum('gross')}</td><td class="num">${sum('adj')}</td><td class="num">${sum('final')}</td><td colspan="2"></td></tr></tfoot>` : ''}</table></div>
  <p class="note">Rule: commission = total eligible monthly revenue × the single tier rate it falls into (flat, not progressive). Tiers: ${S.settings.tiers.map((t, i) => tierRange(i) + ' → ' + t.rate + '%').join(' · ')}.</p></div>`;
},
payouts() {
  const due = []; for (const a of S.affiliates) { const sm = summary(a.id); if (sm.due > 0.005) due.push({a, ms: sm.rows.filter(c => c.pay === 'Unpaid' || c.pay === 'Partly paid'), amt: sm.due}); }
  const ps = S.payouts.slice().sort((x, y) => y.date.localeCompare(x.date));
  return `<div class="head"><div><h1>Payouts</h1><p>What each affiliate is owed, including the current month so far. Pay the full amount or part of it; payments settle the oldest months first.</p></div></div>
  <div class="panel"><h3>Ready to pay</h3>${due.length ? `<div class="scroll"><table class="stack"><thead><tr><th>Affiliate</th><th>Months</th><th class="num">Amount</th><th>Pay to</th><th></th></tr></thead><tbody>${due.map(d => `<tr><td><b>${esc(d.a.name)}</b></td><td>${esc(d.ms.map(c => mLabel(c.m)).join(', '))}</td><td class="num"><b>${inr(d.amt)}</b></td><td>${esc(d.a.payoutMethod)} · ${d.a.payoutMethod === 'UPI' ? esc(d.a.upi || 'not set') : mask(d.a.acct)}</td><td><button class="btn s p" data-act="pay" data-a="${esc(d.a.id)}">Record payment</button></td></tr>`).join('')}</tbody></table></div>` : '<div class="empty">Nothing owed right now.</div>'}</div>
  <div class="panel"><h3>Payout history</h3>${payoutTable(ps, true)}</div>`;
},
reports() {
  const ms = months().slice(-6);
  return `<div class="head"><div><h1>Reports</h1><p>Export the program's records as CSV for accounting, tax or review.</p></div></div>
  <div class="grid g2">${[['repEarn','Affiliate earnings by month','Every affiliate × month: revenue, tier, rate, gross, adjustments, final, status.'],['repPay','Client payments','All payments recorded, with GST, ad spend and eligible revenue.'],['repPo','Payouts','Every payout with amount, method, reference and status.'],['repAud','Audit log','Every change to affiliates, referrals, revenue, commissions and payouts.']].map(([k, t, d]) => `<div class="panel"><h3>${t}</h3><p class="sub">${d}</p><button class="btn" data-act="${k}">Export CSV</button></div>`).join('')}</div>
  <div class="panel"><h3>Affiliate earnings · last 6 months</h3><div class="scroll"><table><thead><tr><th>Affiliate</th>${ms.map(m => `<th class="num">${mLabel(m)}</th>`).join('')}</tr></thead><tbody>${S.affiliates.filter(a => a.status !== 'rejected').map(a => `<tr><td>${esc(a.name)}</td>${ms.map(m => { const c = calc(a.id, m); return `<td class="num">${c.final ? inr(c.final) : '—'}<div class="sub">${c.rev ? c.rate + '%' : ''}</div></td>`; }).join('')}</tr>`).join('')}</tbody></table></div></div>`;
},
audit() {
  const q = (view.aq || '').toLowerCase(); const ls = S.audit.filter(l => !q || (l.action + ' ' + l.detail + ' ' + l.who).toLowerCase().includes(q));
  return `<div class="head"><div><h1>Audit log</h1><p>Every change made in the portal, newest first. Manual adjustments always carry their reason.</p></div><input type="text" placeholder="Search the log" value="${esc(view.aq || '')}" data-chg="aq" style="max-width:280px" aria-label="Search audit log"></div>
  <div class="panel"><div class="scroll"><table class="stack"><thead><tr><th>When</th><th>Who</th><th>Action</th><th>Detail</th></tr></thead><tbody>${ls.slice(0, 300).map(l => `<tr><td style="white-space:nowrap">${fmtTs(l.at)}</td><td>${esc(l.who)}</td><td><b>${esc(l.action)}</b></td><td>${esc(l.detail)}</td></tr>`).join('') || '<tr><td colspan="4" class="empty">No entries.</td></tr>'}</tbody></table></div></div>`;
},
settings() {
  const t = S.settings.tiers;
  return `<div class="head"><div><h1>Program settings</h1><p>Changes apply from the next statement onward. Approved statements keep the rate they were approved at.</p></div></div>
  <form class="panel" id="setForm"><h3>Commission tiers (flat rate on full monthly eligible revenue)</h3>
  <div class="scroll"><table><thead><tr><th>Tier</th><th>Revenue up to (₹)</th><th>Rate (%)</th></tr></thead><tbody>${t.map((x, i) => `<tr><td>Tier ${i + 1}</td><td>${x.upto == null ? '<span class="mute">No limit</span>' : `<input type="number" name="u${i}" value="${x.upto}" min="1" step="1" required>`}</td><td><input type="number" name="r${i}" value="${x.rate}" min="0" max="100" step="0.5" required></td></tr>`).join('')}</tbody></table></div>
  <div class="f2" style="margin-top:14px"><label class="f">Payout target (business days after month close)<input type="number" name="payoutDays" value="${S.settings.payoutDays}" min="1" max="60"></label><label class="f">Minimum payout (₹)<input type="number" name="minPayout" value="${S.settings.minPayout}" min="0"></label><label class="f">Referral link base<input type="text" name="baseUrl" value="${esc(S.settings.baseUrl)}"></label></div>
  <button class="btn p">Save settings</button></form>
  <div class="panel"><h3>Data</h3><p class="sub">Stored in the server's SQLite database. Sample data replaces everything except admin logins.</p><div class="row"><button class="btn" data-act="loadSample">Replace with sample data</button><button class="btn" data-act="wipe">Clear all data</button></div></div>
  <form class="panel" id="emailForm"><h3>Your sign-in email</h3><p class="sub">You currently sign in as <b>${esc(S.me.email)}</b>.</p><div class="f2"><label class="f">New sign-in email<input type="email" name="email" required maxlength="80" autocomplete="username"></label><label class="f">Current password <span>(to confirm)</span><input type="password" name="current" required autocomplete="current-password"></label></div><button class="btn p">Change email</button></form>
  <form class="panel" id="pwForm"><h3>Your admin password</h3><div class="f2"><label class="f">Current password<input type="password" name="current" required autocomplete="current-password"></label><label class="f">New password<input type="password" name="password" required minlength="8" autocomplete="new-password"></label><label class="f">Confirm new password<input type="password" name="confirm" required autocomplete="new-password"></label></div><button class="btn p">Change password</button></form>`;
}};
function affTable(m) {
  const rows = S.affiliates.filter(a => a.status === 'active').map(a => ({a, c: calc(a.id, m)})).sort((x, y) => y.c.rev - x.c.rev);
  if (!rows.length) return '<div class="empty">No active affiliates.</div>';
  return `<div class="scroll"><table class="stack"><thead><tr><th>Affiliate</th><th class="num">Eligible revenue</th><th>Tier</th><th>Distance to next tier</th><th class="num">Est. commission</th></tr></thead><tbody>${rows.map(({a, c}) => { const nt = nextTier(c.rev); return `<tr><td><button class="btn g s" style="padding:0;min-height:0" data-act="affDetail" data-id="${esc(a.id)}"><b>${esc(a.name)}</b></button></td><td class="num">${inr(c.rev)}</td><td>${pill(c.rate + '%')}</td><td>${nt ? `<div class="prog"><i style="width:${Math.min(100, Math.max(0, c.rev) / nt.at * 100)}%"></i></div><span class="sub">${lakh(nt.need)} to ${nt.rate}%</span>` : '<span class="sub">Top tier</span>'}</td><td class="num"><b>${inr(c.final)}</b></td></tr>`; }).join('')}</tbody></table></div>`;
}

/* ---------- forms ---------- */
const affOpts = (sel, filter = a => a.status === 'active') => S.affiliates.filter(filter).map(a => `<option value="${esc(a.id)}" ${a.id === sel ? 'selected' : ''}>${esc(a.name)}</option>`).join('');
function payForm(p) {
  // When editing, amounts are shown as positive numbers (refunds are stored as negatives) and the GST rate is worked back from the saved GST.
  const v = k => p ? Math.abs(+p[k] || 0) : '', gross = v('received'), gst = v('gst');
  const rate = p ? (gross - gst > 0 ? r2(gst * 100 / (gross - gst)) : 0) : 18;
  const opts = S.clients.map(c => `<option value="${esc(c.id)}" ${p && c.id === p.clientId ? 'selected' : ''}>${esc(c.name)} — ${esc(aff(c.affiliateId)?.name || 'unassigned')}</option>`).join('');
  return `<div class="f2"><label class="f">Client<select name="clientId" required>${opts}</select></label><label class="f">Type<select name="type"><option value="payment">Payment received</option><option value="refund" ${p?.type === 'refund' ? 'selected' : ''}>Refund / reversal</option></select></label>
  <label class="f">Date received<input type="date" name="date" value="${p ? esc(p.date) : today()}" required></label><label class="f">Invoice / transaction ref<input type="text" name="ref" value="${p ? esc(p.ref) : ''}" required maxlength="40"></label>
  <label class="f">Amount received (₹, incl. GST)<input type="number" name="received" value="${gross}" min="0" step="0.01" required data-live></label><div class="f2" style="gap:10px"><label class="f">GST rate (%)<input type="number" name="gstRate" min="0" max="100" step="0.01" value="${rate}" data-live></label><label class="f">GST amount (₹) <span>(calculated)</span><input type="number" name="gst" value="${p ? gst : 0}" readonly tabindex="-1" aria-readonly="true" style="background:var(--soft)"></label></div>
  <label class="f">Ad spend passed to Google/Meta (₹)<input type="number" name="adSpend" min="0" step="0.01" value="${p ? v('adSpend') : 0}" data-live></label><label class="f">Other pass-through costs (₹)<input type="number" name="passThrough" min="0" step="0.01" value="${p ? v('passThrough') : 0}" data-live></label></div>
  <div class="calc" id="eligCalc">Eligible revenue: <b>${inr(p ? Math.abs(+p.eligible || 0) : 0)}</b></div><label class="f">Note<input type="text" name="note" value="${p ? esc(p.note || '') : ''}" maxlength="120"></label>`;
}
function liveElig() { const f = $('#dlgForm'); if (!f || !$('#eligCalc')) return; const g = k => +f.elements[k]?.value || 0;
  // The amount received includes GST, so GST = amount × rate / (100 + rate).
  if (f.elements.gstRate) { const rate = Math.max(0, g('gstRate')); f.elements.gst.value = r2(g('received') * rate / (100 + rate)); }
  const e = g('received') - g('gst') - g('adSpend') - g('passThrough'); $('#eligCalc').innerHTML = `Eligible revenue: <b>${inr(e)}</b>${e < 0 ? ' <span style="color:var(--bad)">— deductions exceed amount</span>' : ''}`; }
function affEditor(a) {
  const isNew = !a; a = a || {name: '', email: '', phone: '', code: 'AFF' + (1000 + Math.floor(Math.random() * 9000)), status: 'active', joined: today(), payoutMethod: 'UPI', upi: '', bankName: '', acct: '', ifsc: '', pan: '', gstin: '', note: ''};
  modal(isNew ? 'Add affiliate' : 'Edit ' + a.name, `
  <h3 style="margin-bottom:8px">Profile and sign-in</h3><div class="f2">
   <label class="f">Full name<input type="text" name="name" value="${esc(a.name)}" required maxlength="60"></label>
   <label class="f">Email <span>(sign-in)</span><input type="email" name="email" value="${esc(a.email)}" required maxlength="80"></label>
   <label class="f">Phone<input type="tel" name="phone" value="${esc(a.phone)}" maxlength="20"></label>
   <label class="f">Referral code<input type="text" name="code" value="${esc(a.code)}" required maxlength="20" pattern="[A-Za-z0-9_\-]+" title="Letters, numbers, - and _ only"></label>
   <label class="f">Status<select name="status">${['active','pending','suspended','rejected'].map(x => `<option value="${x}" ${x === a.status ? 'selected' : ''}>${cap(x)}</option>`).join('')}</select></label>
   <label class="f">Partner since<input type="date" name="joined" value="${esc(a.joined)}" required></label>
   <label class="f">${isNew ? 'Initial password' : 'Reset password <span>(optional)</span>'}<input type="password" name="password" ${isNew ? 'required' : ''} minlength="8" autocomplete="new-password"></label></div>
  ${!isNew ? `<p class="sub" style="margin-top:-4px">Changing the referral code changes the affiliate's link; links already shared stop being attributed.</p>` : '<p class="sub" style="margin-top:-4px">Share the email and initial password with the affiliate; they can change it under My account.</p>'}
  <h3 style="margin:10px 0 8px">Payout details</h3><div class="f2">
   <label class="f">Payout method<select name="payoutMethod">${['UPI','Bank transfer'].map(x => `<option ${x === a.payoutMethod ? 'selected' : ''}>${x}</option>`).join('')}</select></label>
   <label class="f">UPI ID<input type="text" name="upi" value="${esc(a.upi)}" placeholder="name@bank" maxlength="60"></label>
   <label class="f">Bank name<input type="text" name="bankName" value="${esc(a.bankName)}" maxlength="60"></label>
   <label class="f">Account number <span>${a.acct ? '(saved: ' + mask(a.acct) + ')' : ''}</span><input type="text" name="acct" inputmode="numeric" maxlength="20" placeholder="${a.acct ? 'Leave blank to keep' : ''}"></label>
   <label class="f">IFSC<input type="text" name="ifsc" value="${esc(a.ifsc)}" maxlength="11"></label>
   <label class="f">PAN<input type="text" name="pan" value="${esc(a.pan)}" maxlength="10"></label>
   <label class="f">GSTIN <span>(if registered)</span><input type="text" name="gstin" value="${esc(a.gstin)}" maxlength="15"></label></div>
  <label class="f">Internal note <span>(admins only)</span><textarea name="note" rows="2" maxlength="300">${esc(a.note || '')}</textarea></label>
  ${!isNew ? `<button type="button" class="btn s" data-act="delAff" data-id="${esc(a.id)}" style="color:var(--bad)">Delete affiliate…</button>` : ''}`,
  isNew ? 'Add affiliate' : 'Save changes', d => { delete d._all; if (!isNew) d.id = a.id; return api('affiliate.save', d); }, true);
}
const reasonField = (label = 'Reason (saved to the audit log)', ph = '') => `<label class="f">${label}<input type="text" name="reason" required maxlength="160" placeholder="${esc(ph)}"></label>`;

/* ---------- actions ---------- */
const A = {
  tab: d => { view.tab = d.k; view.month = null; render(); scrollTo(0, 0); },
  close: closeModal,
  closeBg: (d, e) => { if (e.target.classList.contains('ov')) closeModal(); },
  copy: d => copy(d.t),
  resetLink: d => { const a = aff(d.id); const req = resetReq(a.id); resetDialog(a.name, a.email, req, 'affiliate.resetLink', {id: a.id}); },
  resetAdmin: d => { const r = adminResets().find(x => String(x.userId) === d.id); resetDialog(r.email, r.email, r, 'admin.resetLink', {userId: r.userId}); },
  exitPreview: () => { view.role = 'admin'; view.tab = 'overview'; render(); scrollTo(0, 0); },
  viewAs: d => { view.role = d.id; view.tab = 'overview'; closeModal(); render(); scrollTo(0, 0); },
  loadSample: () => modal('Load sample data?', '<p>This replaces every affiliate, client, payment, statement and payout with a sample program of 5 affiliates, 12 clients and six months of payments. Admin logins are kept.</p>', 'Load sample', () => { view.role = 'admin'; return api('data.sample'); }),
  wipe: () => modal('Clear all data?', '<p>Every affiliate (and their login), client, payment, statement and payout will be deleted. Admin logins and settings are kept. This cannot be undone.</p>', 'Clear everything', () => api('data.wipe')),
  addAff: () => affEditor(null),
  editAff: d => affEditor(aff(d.id)),
  delAff: d => { const a = aff(d.id); modal('Delete ' + a.name + '?', '<p>Only affiliates with no clients, statements or payouts can be deleted. Their login is removed too.</p>' + reasonField(), 'Delete affiliate', x => api('affiliate.delete', {id: a.id, reason: x.reason})); },
  affSet: d => { const a = aff(d.id); if (d.s === 'active') return api('affiliate.status', {id: a.id, status: 'active'});
    modal(`${d.s === 'suspended' ? 'Suspend' : 'Reject'} ${a.name}?`, reasonField() + (d.s === 'suspended' ? '<p class="sub">Existing approved commissions remain payable under the program terms.</p>' : '<p class="sub">Rejected affiliates can no longer sign in.</p>'), d.s === 'suspended' ? 'Suspend' : 'Reject', x => api('affiliate.status', {id: a.id, status: d.s, reason: x.reason})); },
  affDetail: d => { const a = aff(d.id), s = summary(a.id); modal(a.name, `<p class="sub">${esc(a.email)} · ${esc(a.phone)} · code ${esc(a.code)} · ${esc(a.status)} · since ${fmtDate(a.joined)}</p>
    <div class="kpis"><div class="kpi"><small>Lifetime commission</small><b>${lakh(s.life)}</b></div><div class="kpi"><small>Unpaid</small><b>${lakh(s.unpaid)}</b></div><div class="kpi"><small>Paid</small><b>${lakh(s.paid)}</b></div><div class="kpi"><small>Client revenue</small><b>${lakh(s.rev)}</b></div></div>
    <h3>Statements</h3>${stmtTable(s.rows.filter(r => r.rev || r.adj || r.st).reverse())}<h3 style="margin-top:14px">Clients</h3><p>${clientsOf(a.id).map(c => esc(c.name) + ' (' + esc(c.status) + ')').join(', ') || 'None yet'}</p>
    <h3 style="margin-top:14px">Profile &amp; payout details</h3><p class="sub" style="margin:6px 0 10px">As saved by the affiliate under My account (or by an admin).</p>
    <div class="scroll"><table class="stack"><tbody>${[['Full name', a.name], ['Email', a.email], ['Phone', a.phone], ['Payout method', a.payoutMethod], ['UPI ID', a.upi], ['Bank name', a.bankName], ['Account number', a.acct], ['IFSC', a.ifsc], ['PAN', a.pan], ['GSTIN', a.gstin]].map(([k, v]) => `<tr><th style="width:38%">${k}</th><td>${v ? esc(v) : '<span class="mute">Not provided</span>'}</td></tr>`).join('')}</tbody></table></div>
    <div class="row" style="margin-top:14px"><button type="button" class="btn b" data-act="viewAs" data-id="${esc(a.id)}">Open ${esc(a.name.split(' ')[0])}'s portal</button><button type="button" class="btn" data-act="editAff" data-id="${esc(a.id)}">Edit details</button></div>`, null, null, true); },
  leadOk: d => { const l = S.leads.find(x => x.id === d.id); modal('Approve referral: ' + l.company, `${l.dupOf ? `<p style="color:var(--bad)">Possible duplicate of ${esc(l.dupOf)} — check before approving.</p>` : ''}<label class="f">Client name<input type="text" name="name" value="${esc(l.company)}" required></label><label class="f">Attribute to<select name="aff">${affOpts(l.affiliateId)}</select></label><div class="f">Services${svcChecks(l.services || [])}</div>`, 'Approve and create client', x => api('lead.approve', {id: l.id, name: x.name, affiliateId: x.aff, services: x._all.getAll('svc')})); },
  leadNo: d => { const l = S.leads.find(x => x.id === d.id); modal('Reject referral: ' + l.company, reasonField('Reason (visible to the affiliate)', 'e.g. existing DigitalRyze client'), 'Reject', x => api('lead.reject', {id: l.id, reason: x.reason})); },
  addClient: () => modal('Add referred client', `<label class="f">Client name<input type="text" name="name" required maxlength="80"></label><div class="f2"><label class="f">Affiliate<select name="aff">${affOpts()}</select></label><label class="f">Referral date<input type="date" name="date" value="${today()}" required></label></div><div class="f">Services${svcChecks()}</div>`, 'Add client', x => api('client.add', {name: x.name, affiliateId: x.aff, date: x.date, services: x._all.getAll('svc')})),
  reassign: d => { const c = client(d.id); modal('Reassign ' + c.name, `<label class="f">New affiliate<select name="aff">${affOpts(c.affiliateId, a => a.status !== 'rejected')}</select></label>${reasonField('Reason (required)')}<p class="sub">Approved months stay with the original affiliate. Open months move with the client.</p>`, 'Reassign', x => api('client.reassign', {id: c.id, affiliateId: x.aff, reason: x.reason})); },
  clientToggle: d => api('client.toggle', {id: d.id}),
  addPay: () => { if (!S.clients.length) return toast('Add a client first'); modal('Record client payment', payForm(), 'Save payment', x => { delete x._all; if (view.month !== 'all') view.month = x.date.slice(0, 7); return api('payment.add', x); }); },
  importPay: () => modal('Import payments from CSV', `<p class="sub">One row per payment: <code>client name, date (YYYY-MM-DD), reference, received, GST, ad spend, pass-through</code>. Client names must match existing clients. Duplicate references are skipped.</p><textarea name="csv" rows="8" required placeholder="ABC Technologies,2026-12-05,DRZ-INV-3001,59000,9000,0,0"></textarea>`, 'Import', x => api('payment.import', {csv: x.csv})),
  revClear: () => { view.raf = view.rcl = ''; view.rp = 1; render(); },
  revPage: d => { view.rp = +d.p; render(); },
  editPay: d => { const p = S.payments.find(x => x.id === d.id); modal('Edit payment ' + p.ref, payForm(p) + reasonField('Reason for the change', 'e.g. wrong amount entered'), 'Save changes', x => { delete x._all; if (view.month !== 'all') view.month = x.date.slice(0, 7); return api('payment.update', {...x, id: p.id}); }); },
  delPay: d => { const p = S.payments.find(x => x.id === d.id); modal('Remove payment ' + p.ref + '?', reasonField(), 'Remove', x => api('payment.delete', {id: p.id, reason: x.reason})); },
  adjust: d => { const a = aff(d.a); modal(`Adjustment · ${a.name} · ${mLabel(d.m)}`, '<label class="f">Amount (₹) <span>— negative to deduct</span><input type="number" name="amt" step="0.01" required></label>' + reasonField('Reason (required, visible to the affiliate)'), 'Add adjustment', x => api('statement.adjust', {affiliateId: a.id, month: d.m, amount: x.amt, reason: x.reason})); },
  approve: d => api('statement.approve', {affiliateId: d.a, month: d.m}),
  approveAll: d => { const list = S.affiliates.filter(a => calc(a.id, d.m).status === 'Pending approval'); modal(`Approve ${list.length} statements for ${mLabel(d.m)}?`, `<p>Total ${inr(list.reduce((s, a) => s + calc(a.id, d.m).final, 0))}. Approved statements are locked.</p>`, 'Approve all', () => api('statement.approveAll', {month: d.m})); },
  unapprove: d => api('statement.reopen', {affiliateId: d.a, month: d.m}),
  pay: d => { const a = aff(d.a); const sm = summary(a.id); const ms = sm.rows.filter(c => c.pay === 'Unpaid' || c.pay === 'Partly paid'); const amt = sm.due;
    modal('Record payment · ' + a.name, `<div class="calc">Unpaid months: ${esc(ms.map(c => mLabel(c.m)).join(', '))}<br>Owed now: <b>${inr(amt)}</b></div><div class="f2"><label class="f">Amount paid (₹) <span>(full or part)</span><input type="number" name="amount" value="${amt}" min="0.01" max="${amt}" step="0.01" required></label><label class="f">TDS withheld (₹) <span>(part of the amount)</span><input type="number" name="tds" value="0" min="0" step="0.01"></label><label class="f">Payment date<input type="date" name="date" value="${today()}" required></label><label class="f">Method<select name="method"><option ${a.payoutMethod === 'UPI' ? 'selected' : ''}>UPI</option><option ${a.payoutMethod !== 'UPI' ? 'selected' : ''}>Bank transfer</option></select></label><label class="f">Transaction reference<input type="text" name="ref" maxlength="40"></label><label class="f">Status<select name="status"><option value="processing">Processing</option><option value="paid">Paid</option></select></label></div><p class="sub">Paying to ${a.payoutMethod === 'UPI' ? esc(a.upi || 'UPI not set') : esc(a.bankName) + ' ' + mask(a.acct)}</p>`, 'Record payment', x => { delete x._all; return api('payout.create', {...x, affiliateId: a.id}); }); },
  poPaid: d => { const p = S.payouts.find(x => x.id === d.id); modal('Mark payout paid', `<label class="f">Transaction reference<input type="text" name="ref" value="${esc(p.ref)}" required maxlength="40"></label><label class="f">Payment date<input type="date" name="date" value="${today()}" required></label>`, 'Mark paid', x => api('payout.paid', {id: p.id, ref: x.ref, date: x.date})); },
  poFail: d => unpay(d.id, 'failed'),
  poRev: d => unpay(d.id, 'reversed'),
  expStmt: d => { const a = aff(d.a); exportCsv(`${a.code}-statements.csv`, [['Month','Eligible revenue','Tier','Rate %','Gross','Adjustments','Final','Paid','Status'], ...summary(a.id).rows.filter(r => r.rev || r.adj || r.st).map(c => [c.m, c.rev, c.tier + 1, c.rate, c.gross, c.adj, c.final, c.paidPart, c.pay])]); },
  repEarn: () => { const rows = [['Affiliate','Code','Month','Eligible revenue','Rate %','Gross','Adjustments','Final','Approval','Payment']]; for (const a of S.affiliates) for (const c of summary(a.id).rows) { const m = c.m; if (c.rev || c.adj || c.st) rows.push([a.name, a.code, m, c.rev, c.rate, c.gross, c.adj, c.final, c.status, c.pay]); } exportCsv('affiliate-earnings.csv', rows); },
  repPay: () => exportCsv('client-payments.csv', [['Date','Client','Affiliate','Reference','Type','Received','GST','Ad spend','Pass-through','Eligible'], ...S.payments.map(p => { const c = client(p.clientId); return [p.date, c?.name, aff(c?.affiliateId)?.name, p.ref, p.type, p.received, p.gst, p.adSpend, p.passThrough, p.eligible]; })]),
  repPo: () => exportCsv('payouts.csv', [['Affiliate','Periods','Amount','TDS','Date','Method','Reference','Status'], ...S.payouts.map(p => [aff(p.affiliateId)?.name, p.periods.join(' '), p.amount, p.tds || 0, p.date, p.method, p.ref, p.status])]),
  repAud: () => exportCsv('audit-log.csv', [['When','Who','Action','Detail'], ...S.audit.map(l => [l.at, l.who, l.action, l.detail])]),
};
function unpay(id, s) { modal(`Mark payout ${s}?`, reasonField() + '<p class="sub">The months return to “Approved, awaiting payout”.</p>', cap(s), x => api('payout.unpay', {id, status: s, reason: x.reason})); }

/* ---------- events ---------- */
document.addEventListener('click', e => {
  const b = e.target.closest('[data-act]'); if (!b || b.disabled) return; const f = A[b.dataset.act]; if (!f) return;
  if (!b.classList.contains('ov')) e.preventDefault();
  f(b.dataset, e);
});
document.addEventListener('input', e => {
  if (e.target.matches('[data-live]')) liveElig();
  const k = e.target.dataset?.chg;
  if (k === 'camp') { view.camp = e.target.value.trim().replace(/[^\w-]/g, ''); const a = aff(view.role); const full = S.settings.baseUrl + a.code + (view.camp ? '&utm_campaign=' + encodeURIComponent(view.camp) : ''); $('#fullLink').textContent = full; $('#fullLink').nextElementSibling.dataset.t = full; }
  if (k === 'cq') { view.cq = e.target.value; clearTimeout(window._cq); window._cq = setTimeout(() => { render(); const i = document.querySelector('[data-chg=cq]'); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }, 250); }
  if (k === 'aq') { view.aq = e.target.value; clearTimeout(window._aq); window._aq = setTimeout(() => { render(); const i = document.querySelector('[data-chg=aq]'); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }, 250); }
});
document.addEventListener('change', e => {
  if (e.target.id === 'roleSel') { view.role = e.target.value; view.tab = 'overview'; view.month = null; render(); return; }
  const k = e.target.dataset?.chg;
  if (k === 'month') { view.month = e.target.value || null; view.rp = 1; render(); }
  if (k === 'raf') { view.raf = e.target.value; view.rp = 1; render(); }
  if (k === 'rcl') { view.rcl = e.target.value; view.rp = 1; render(); }
  if (k === 'af') { view.af = e.target.value; render(); }
  if (k === 'cs') { view.cs = e.target.value; render(); }
});
document.addEventListener('submit', async e => {
  const f = e.target; if (!['leadForm', 'acctForm', 'setForm', 'pwForm', 'emailForm'].includes(f.id)) return;   // other forms (sign out, dialogs) handle themselves
  e.preventDefault(); const d = Object.fromEntries(new FormData(f)); const btn = f.querySelector('button.p'); if (btn) btn.disabled = true;
  if (f.id === 'leadForm') { d.services = new FormData(f).getAll('svc'); delete d.svc; if (!isAdminUser() || view.role !== 'admin') d.affiliateId = view.role; await api('lead.submit', d); }
  if (f.id === 'acctForm') { d.affiliateId = view.role; await api('account.update', d); }
  if (f.id === 'setForm') { await api('settings.save', {tiers: S.settings.tiers.map((x, i) => ({upto: x.upto == null ? null : d['u' + i], rate: d['r' + i]})), payoutDays: d.payoutDays, minPayout: d.minPayout, baseUrl: d.baseUrl}); }
  if (f.id === 'pwForm') { if (await api('me.password', d)) f.reset(); }
  if (f.id === 'emailForm') { if (await api('me.email', d)) setTimeout(() => location.reload(), 1200); }
  if (btn && document.body.contains(btn)) btn.disabled = false;
});
document.addEventListener('keydown', e => { if (e.key === 'Escape' && $('.ov')) closeModal(); });

loadState();
}
