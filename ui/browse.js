import { api } from './api.js';
import { $, external, html, notice, num } from './dom.js';
import { choose, selected } from './queue.js';

let meta,
  result = {
    rows: [],
    page: 1,
    total: 0
  },
  current = null;
let serial = 0,
  detailRequest = 0;
let filters = new URLSearchParams(localStorage.getItem('job-filter') || '');
const presets = () => JSON.parse(localStorage.getItem('job-presets') || '[]');

export function syncSelection() {
  document.querySelectorAll('[data-check]').forEach(el => el.checked = selected(el.dataset.check));
  if ($('detailSelect')) $('detailSelect').textContent = selected(current?.code) ? '移出待投递' : '＋ 加入待投递';
}

async function selectJob(code, on) {
  if (!(await choose(code, on))) syncSelection();
}

function listRows() {
  $('count').textContent = '岗位列表　' + num(result.total);
  $('page').textContent = result.page + ' / ' + Math.max(1, Math.ceil(result.total / 20));
  $('prev').disabled = result.page === 1;
  $('next').disabled = result.page * 20 >= result.total;
  $('rows').innerHTML = result.rows.map(r => '<div class="jobrow" data-code="' + r.code + '"><input aria-label="勾选 ' +
    html(r.title) + '" type="checkbox" data-check="' + r.code + '" ' + (selected(r.code) ? 'checked' : '') +
    '><div class="rowbody"><div class="rowtitle" role="button" tabindex="0">' + html(r.title) + '</div><small>' +
    html(r.company) + '　' + html(r.city) + '</small><div class="tags">' +
    [r.kind, r.category, r.size].map(x => '<span class="tag">' + html(x) + '</span>').join('') +
    (r.low != null ? '<span class="price">' + html(r.pay) + '</span>' : '') +
    (r.eligibility ? '<span class="tag eligibility' + (r.eligibility.status === '不符合' ? ' bad' : '') +
      '" title="' + html(r.eligibility.reason) + '">' + html(r.eligibility.status) + '</span>' : '') + '</div><small>' +
    html(r.low == null ? '薪资未披露　' : '') + '截止 ' + html(r.deadline || '未披露') +
    '</small></div></div>').join('') || '<p class="empty">没有符合条件的岗位，可调整地区或清空筛选。</p>';
  $('rows').scrollTop = 0;
}

function chips() {
  const names = {
    currency: '币种',
    period: '周期',
    since: '发布自',
    until: '截止前',
    min: '薪资下限',
    eligibility: '毕业资格',
    known: '薪资已披露'
  };
  const entries = [...filters].filter(([k]) => !['region', 'order', 'page', 'q', 'currency', 'period'].includes(k));
  $('chips').innerHTML = entries.map(([k, v]) => '<button data-chip="' + html(k) + '" data-value="' + html(v) + '">' +
    html(k === 'known' ? names.known : (names[k] ? names[k] + ' ' : '') + v) + ' ×</button>').join(' ');
  document.querySelectorAll('[data-region]').forEach(el => el.classList.toggle('active', el.dataset.region === (filters.get('region') || '')));
  $('order').value = filters.get('order') || 'recent';
}

async function search(page = 1) {
  const degrees = filters.getAll('degree');
  filters.delete('degree');
  for (const degree of new Set(degrees.map(v => meta.degree_aliases?.[v] || v))) filters.append('degree', degree);
  const call = ++serial;
  const keyword = $('query').value.trim();
  filters.set('page', keyword ? 1 : page);
  localStorage.setItem('job-filter', filters);
  chips();
  const request = new URLSearchParams(filters);
  request.set('page', page);
  if (keyword) request.set('q', keyword);
  const data = await api('jobs?' + request);
  if (call !== serial) return;
  result = data;
  listRows();
  if (data.rows.length) await show(data.rows[0].code, false);
  else {
    detailRequest++;
    current = null;
    $('detail').innerHTML = '<p class="empty">暂无可预览岗位。</p>';
  }
}

async function show(code, mobile = true) {
  const call = ++detailRequest;
  if (mobile) document.querySelector('.split').classList.add('reading');
  document.querySelectorAll('.jobrow').forEach(el => el.classList.toggle('chosen', el.dataset.code === code));
  const j = await api('job/' + code);
  if (call !== detailRequest) return;
  current = j;
  const facts = [['公司规模', j.size], ['工作地点', j.city], ['招聘类型', j.kind], ['薪资', j.pay], ['学历要求', j.degree], ['毕业届次', j.graduation], ['截止日期', j.deadline]];
  const source = {
    seek: 'JobSpy · Jobsdb',
    indeed: 'JobSpy · Indeed',
    linkedin: 'JobSpy · LinkedIn',
    opencli_boss: 'OpenCLI · BOSS 直聘',
    opencli_51job: 'OpenCLI · 前程无忧',
    opencli_zhaopin: 'OpenCLI · 智联招聘',
    opencli_liepin: 'OpenCLI · 猎聘',
    opencli_nowcoder: 'OpenCLI · 牛客',
    opencli_shixiseng: 'OpenCLI · 实习僧',
    job_radar: 'job_radar · 招聘快照'
  }[j.source] || j.source;
  $('detail').innerHTML = '<button class="back">‹ 返回列表</button><div class="detailtop"><span class="tile">' +
    html(j.company.slice(0, 1)) + '</span><div class="byline"><b>' + html(j.company) + '</b><small>' + html(j.region) +
    '　/　' + html(j.category) + '　/　' + html(source) + '</small></div></div><h2>' + html(j.title) +
    '</h2><div class="detailActions"><button id="detailSelect" class="primary"></button>' + external(j.url, '查看招聘原文 ↗') +
    '</div><dl class="facts">' + facts.map(([k, v]) => '<div><dt>' + k + '</dt><dd>' + html(v || '未披露') +
    '</dd></div>').join('') + '</dl><h3>职位介绍</h3><div class="raw">' + html(j.description || '来源未收录岗位正文，可打开招聘原文查看。') +
    '</div><h3>来源与记录</h3><div class="source">' + html(j.scope || '招聘来源') + '　' + html(source) + '　' +
    external(j.url, j.host) + '<br>发布 ' + html(j.posted || '未披露') + '　·　收录 ' + html(j.first) + '　·　最近观测 ' +
    html(j.observed || '未知') + '<br>职类依据岗位标题与来源分类整理。大陆薪资未注明币种时按人民币展示。<br>申请渠道　' + html(j.channel) + '　' +
    html(j.recipient) + '</div>';
  if (j.sources?.length > 1) {
    const links = document.createElement('p');
    links.innerHTML = '收录来源　' + j.sources.map(s => external(s.url, s.platform || s.source || s.url)).join(' · ');
    $('detail').querySelector('.source').append(links);
  }
  const evidence = j.size_info;
  if (evidence) {
    const note = document.createElement('p');
    note.className = 'srcmeta';
    const count = evidence.scope.includes('下限') ? '至少 ' + num(evidence.employees) : num(evidence.employees);
    note.innerHTML = html(evidence.scope) + '　' + count + ' 人　' + external(evidence.evidence, '人数来源 ↗') + '　资料核对 ' + html(evidence.checked);
    $('detail').querySelector('.facts').after(note);
  }
  const verdict = j.eligibility;
  if (verdict) {
    const note = document.createElement('p');
    note.className = 'srcmeta';
    note.innerHTML = '毕业资格　' + html(verdict.status) + '　' + html(verdict.reason) +
      (verdict.source_url ? '　' + external(verdict.source_url, '规则来源 ↗') : '') +
      (verdict.observed_at ? '　核对 ' + html(verdict.observed_at.slice(0, 10)) : '');
    $('detail').querySelector('.facts').after(note);
  }
  $('detail').scrollTop = 0;
  syncSelection();
  $('detailSelect').onclick = () => selectJob(code, !selected(code));
  document.querySelector('.back').onclick = () => document.querySelector('.split').classList.remove('reading');
}

function filterDialog() {
  const labels = {
    size: '公司规模',
    category: '岗位方向',
    kind: '招聘类型',
    degree: '岗位最低学历要求',
    graduation: '毕业届次'
  };
  $('facets').innerHTML = ['size', 'kind', 'category', 'degree', 'graduation'].map(k => '<h3>' + labels[k] + '</h3>' +
    (k === 'size' ? '<p class="muted">' + html(meta.size_rule) + '</p>' : '') + '<div class="checks">' +
    meta.facets[k].map(v => '<label><input name="' + k + '" type="checkbox" value="' + html(v) + '" ' +
    (filters.getAll(k).includes(v) ? 'checked' : '') + '>' + html(v) + '</label>').join('') + '</div>').join('');
  const form = $('filterForm');
  for (const key of ['city', 'min', 'since', 'until', 'eligibility']) form.elements[key].value = filters.get(key) || '';
  form.elements.currency.value = filters.get('currency') || 'CNY';
  form.elements.period.value = filters.get('period') || 'monthly';
  form.elements.known.checked = filters.has('known');
  $('filters').showModal();
}

function readForm() {
  const next = new URLSearchParams();
  for (const k of ['region', 'order']) if (filters.get(k)) next.set(k, filters.get(k));
  for (const [k, v] of new FormData($('filterForm'))) if (v) next.append(k, v);
  return next;
}

export function initBrowse(metadata) {
  meta = metadata;
  if (filters.has('q')) {
    filters.delete('q');
    filters.delete('page');
  }
  $('query').value = '';
  $('summary').textContent = '中国大陆 ' + num(meta.groups.CN || 0) + ' 个岗位　 /　中国香港 ' + num(meta.groups.HK || 0) + ' 个岗位';
  $('stamp').textContent = '最近观测 ' + (meta.stamp || '未知');
  if (meta.refresh_status?.length) $('stamp').title = meta.refresh_status.join('\n');
  $('rows').onclick = e => {
    const el = e.target.closest('[data-code]');
    if (el && !e.target.matches('input')) show(el.dataset.code);
  };
  $('rows').onkeydown = e => {
    if (e.key === 'Enter' && e.target.classList.contains('rowtitle')) show(e.target.closest('[data-code]').dataset.code);
  };
  $('rows').onchange = e => {
    if (e.target.dataset.check) selectJob(e.target.dataset.check, e.target.checked);
  };
  $('prev').onclick = () => search(result.page - 1);
  $('next').onclick = () => search(result.page + 1);
  $('searchGo').onclick = () => search();
  $('query').onkeydown = e => {
    if (e.key === 'Enter') $('searchGo').click();
  };
  $('order').onchange = e => {
    filters.set('order', e.target.value);
    search();
  };
  $('regions').onclick = e => {
    if ('region' in e.target.dataset) {
      filters.delete('region');
      if (e.target.dataset.region) filters.set('region', e.target.dataset.region);
      search();
    }
  };
  $('chips').onclick = e => {
    if (e.target.dataset.chip) {
      filters.delete(e.target.dataset.chip, e.target.dataset.value);
      search();
    }
  };
  $('openFilters').onclick = filterDialog;
  $('filterForm').onsubmit = e => {
    e.preventDefault();
    filters = readForm();
    $('filters').close();
    search();
  };
  $('reset').onclick = () => {
    filters = new URLSearchParams();
    $('query').value = '';
    $('filters').close();
    search();
  };
  $('saveFilter').onclick = () => {
    const name = prompt('为这个筛选组合起个名字');
    if (!name?.trim()) return;
    const p = presets().filter(x => x.name !== name);
    const saved = readForm();
    if ($('query').value.trim()) saved.set('q', $('query').value.trim());
    p.push({
      name,
      query: saved.toString()
    });
    localStorage.setItem('job-presets', JSON.stringify(p));
    notice('筛选组合已保存');
  };
  $('saved').onclick = () => {
    const p = presets();
    $('savedRows').innerHTML = p.map((s, i) => '<button data-preset="' + i + '">' + html(s.name) + '</button>').join(' ') || '<p class="muted">在筛选条件中点「保存组合」即可添加。</p>';
    $('savedBox').showModal();
  };
  $('savedRows').onclick = e => {
    if ('preset' in e.target.dataset) {
      filters = new URLSearchParams(presets()[e.target.dataset.preset].query);
      $('query').value = filters.get('q') || '';
      filters.delete('q');
      $('savedBox').close();
      search();
    }
  };
}

export function searchSavedPage() {
  return search(Number(filters.get('page')) || 1);
}
