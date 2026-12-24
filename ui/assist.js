import { api } from './api.js';
import { $, html, notice } from './dom.js';
import { loadQueue, queue } from './queue.js';

let assistJob = null,
  assistToken = null,
  assistRows = [];
const checkedFields = () => Array.from($('assistFields').querySelectorAll('input:checked'), input => Number(input.value));

function assistControls(busy) {
  $('scanAssist').disabled = busy || !assistJob?.session;
  $('endAssist').disabled = busy;
  $('applyAssist').disabled = busy || !assistToken || !checkedFields().length;
  $('applyAssist').textContent = '填写所选（' + checkedFields().length + '）';
}

function assistField(r, i) {
  const name = html(r.label || '未命名字段') + (r.required ? ' *' : '');
  const id = 'assist-check-' + i;
  const select = r.choices.length > 1 || !r.value && r.choices.length ? '<select aria-label="选择经历" data-row="' + i + '">' +
    (r.value ? '' : '<option value="">请选择经历</option>') + r.choices.map(c => '<option ' +
    (c.source === r.source ? 'selected' : '') + '>' + html(c.source) + '</option>').join('') + '</select>' : '';
  return '<div class="assistRow"><input id="' + id + '" type="checkbox" value="' + i + '" ' +
    (!r.value ? 'disabled' : r.ai ? '' : 'checked') + '>' + '<div><label for="' + id + '">' + name + '</label><small>' +
    html([r.heading, select ? '' : r.source, r.ai ? 'AI 建议' : ''].filter(Boolean).join(' · ')) + '</small>' + select +
    '</div>' + '<span class="assistValue">' + html(r.value || r.skip) + '</span></div>';
}

export async function startAssist(code) {
  const row = queue.find(r => r.code === code);
  if (!row) return;
  assistJob = {
    code,
    version: row.version
  };
  assistToken = null;
  $('assistAI').checked = false;
  $('assistFields').replaceChildren();
  $('assistTarget').textContent = row.company + ' · ' + row.title;
  $('assistStatus').textContent = '正在打开专用 Edge 窗口并核对招聘主体与岗位…';
  $('assistDialog').showModal();
  assistControls(true);
  try {
    const info = await api('assist/open', assistJob);
    assistJob.session = info.session;
    $('assistStatus').textContent = '已连接 ' + info.site + '。请打开要填写的页面，再点击“识别当前页”。';
    await loadQueue();
  } catch (err) {
    $('assistStatus').textContent = err.message;
  } finally {
    assistControls(false);
  }
}

export function initAssist() {
  $('assistFields').onchange = e => {
    if (e.target.tagName === 'SELECT') {
      const box = e.target.closest('.assistRow');
      const row = assistRows[Number(e.target.dataset.row)];
      const choice = row.choices.find(c => c.source === e.target.value);
      box.querySelector('.assistValue').textContent = choice?.value || row.skip;
      const input = box.querySelector('input');
      input.disabled = !choice;
      input.checked = !!choice;
    }
    assistControls(false);
  };
  $('assistDialog').oncancel = e => e.preventDefault();
  $('scanAssist').onclick = async () => {
    assistToken = null;
    $('assistFields').replaceChildren();
    assistControls(true);
    $('assistStatus').textContent = '正在读取当前页的可见字段…';
    try {
      const data = await api('assist/scan', {
        ...assistJob,
        ai: $('assistAI').checked
      });
      assistToken = data.token;
      const count = data.rows.filter(r => r.value).length;
      $('assistStatus').textContent = data.warning + '识别 ' + data.rows.length + ' 项，可填 ' + count + ' 项。请核对每段经历的顺序，AI 建议需手动勾选。';
      assistRows = data.rows;
      $('assistFields').innerHTML = data.rows.map(assistField).join('');
    } catch (err) {
      $('assistStatus').textContent = err.message;
    } finally {
      assistControls(false);
    }
  };
  $('applyAssist').onclick = async () => {
    const indices = checkedFields();
    if (!assistToken || !indices.length) return;
    const token = assistToken;
    const choices = Object.fromEntries([...$('assistFields').querySelectorAll('select')].map(s => [s.dataset.row, s.value]));
    assistToken = null;
    $('assistFields').replaceChildren();
    assistControls(true);
    $('assistStatus').textContent = '正在填写并回读核对…';
    try {
      const data = await api('assist/fill', {
        ...assistJob,
        token,
        indices,
        choices
      });
      $('assistStatus').textContent = '已填并验证 ' + data.filled + ' 项，需复核 ' + data.skipped + ' 项。请在官网核对后翻页，或重新识别。未点击提交。';
    } catch (err) {
      $('assistStatus').textContent = err.message;
    } finally {
      assistControls(false);
    }
  };
  $('endAssist').onclick = async () => {
    if (assistJob?.session && !window.confirm('即将关闭专用网申窗口，请先在官网保存未完成的内容。确定关闭吗？')) return;
    assistControls(true);
    try {
      if (assistJob?.session) await api('assist/close', {
        session: assistJob.session
      });
    } catch (err) {
      notice(err.message);
    } finally {
      assistJob = null;
      assistToken = null;
      assistRows = [];
      $('assistDialog').close();
      $('assistFields').replaceChildren();
      await loadQueue();
    }
  };
}
