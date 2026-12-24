import { api } from './api.js';
import { $, html, notice } from './dom.js';
import { busy, loadQueue, queue, typicalSeconds } from './queue.js';

export const canGenerate = row => !row.assisting && row.selected && !busy.includes(row.status) && !(row.version && row.status === '可预览');
export const canUpdate = row => !row.assisting && row.selected && row.version && row.status === '可预览';
const cliFailed = row => row.status === '需处理' && !row.version && row.note?.startsWith('未找到 Codex CLI');

export function generateButton(row) {
  const label = cliFailed(row) ? '重试生成简历' : row.status === '生成中' ? '生成中…' : row.version && row.status === '可预览' ? '更新简历' : '生成简历';
  return '<button class="primary generate-job" data-generate-job="' + html(row.code) + '" ' +
    (canGenerate(row) || canUpdate(row) ? '' : 'disabled') + '>' + label + '</button>';
}

export async function generateResumes(rows, update = false) {
  const items = Object.fromEntries(rows.filter(update ? canUpdate : canGenerate).map(row => [row.code, row.version]));
  if (!Object.keys(items).length) return;
  const result = await api(update ? 'batch/regenerate' : 'batch/generate', {
    items
  });
  notice(result.queued ? '已排入 ' + result.queued + ' 个生成任务' : '岗位状态已更新，请查看当前进度。');
  await loadQueue();
}

export function queueNote(row) {
  const time = html(row.stamp?.replace('T', ' ') || '');
  if (row.status === '生成中') {
    const stage = html(row.note || '任务已接收，正在生成简历');
    const percent = Number(row.generation_percent) || 0;
    const elapsed = Math.max(0, Math.floor(Date.now() / 1000) - row.generation_started);
    const duration = row.generation_started ? '已用 ' + Math.floor(elapsed / 60) + ' 分 ' + elapsed % 60 + ' 秒' : '等待前序任务';
    let reference = '';
    if (typicalSeconds) {
      const estimate = s => s < 60 ? s + ' 秒' : Math.floor(s / 60) + ' 分 ' + s % 60 + ' 秒';
      if (!row.generation_started) reference = ' · 开始后参考约 ' + estimate(typicalSeconds);
      else if (elapsed >= typicalSeconds) reference = ' · 已超过历史参考用时，仍在处理';
      else reference = ' · 按历史用时估算，还需约 ' + estimate(typicalSeconds - elapsed);
    }
    return '<div class="resume-progress" role="status"><strong>生成进度 ' + percent + '%</strong><span>' + stage +
      '</span><progress aria-label="简历生成进度" max="100" value="' + percent + '"></progress><small>' + duration + reference +
      '</small></div>';
  }
  if (row.status === '可预览' && row.note) return '<p>' + html(row.note) + '</p>';
  if (cliFailed(row) && row.note.includes('请在 Codex 桌面环境中启动工作台')) {
    return '<p role="status">上次生成未找到 Codex CLI。点击「重试生成简历」可单独重试此岗位。　' + time + '</p>';
  }
  if (row.status === '可预览' && row.generation_seconds) return '<p>生成完成 100%　·　用时 ' + Math.floor(row.generation_seconds / 60) + ' 分 ' + row.generation_seconds % 60 + ' 秒</p>';
  if (row.status === '需处理' && row.note?.includes('Resume Matcher create_master_resume 失败') && row.note.includes('customSections')) {
    return '<p role="status">底稿中的自定义栏目格式未通过 Resume Matcher 校验，本次未生成 PDF。</p>';
  }
  return '<p>' + html(row.note) + (row.note && time ? '　' : '') + time + '</p>';
}

function revisionPath(row) {
  return 'revision/' + row.code + '/' + row.version;
}
let editingRow;

export async function showRevision(row) {
  const data = await api(revisionPath(row));
  editingRow = row;
  $('editTarget').textContent = row.company + ' · ' + row.title;
  $('editFields').innerHTML = data.fields.map(f => '<label>' + html(f.label) + '<textarea rows="3">' + html(f.text) + '</textarea></label>').join('');
  $('editResume').showModal();
}

async function saveRevision(row, body) {
  const result = await api(revisionPath(row), body);
  await loadQueue();
  const current = queue.find(r => r.code === row.code && r.version === result.version);
  if (current) {
    if ($('editResume').open) $('editResume').close();
    document.querySelector('[data-pdf="/api/file/' + row.code + '/' + result.version + '/pdf"]')?.click();
    notice('已保存为本岗位的投递版本，请核对预览。');
  }
}

export function uploadRevision(row) {
  const input = document.createElement('input');
  input.type = 'file';
  input.accept = 'application/pdf,.pdf';
  input.onchange = async () => {
    if (!input.files.length) return;
    const body = new FormData();
    body.append('pdf', input.files[0]);
    notice('正在检查终稿并生成预览…');
    await saveRevision(row, body);
  };
  input.click();
}

export function previewResume(e) {
  const {
    pdf,
    pages
  } = e.target.dataset;
  if (!pdf) return;
  $('previewBody').innerHTML = '<p><a href="' + html(pdf) + '" target="_blank" rel="noopener">打开 PDF 原文件 ↗</a></p>' + Array.from({
    length: Number(pages)
  }, (_, i) => '<img alt="简历第 ' + (i + 1) + ' 页" src="' + html(pdf.replace(/pdf$/, 'page-' + String(i + 1).padStart(3, '0') + '.png')) + '">').join('');
  $('preview').showModal();
}

export function initRevisions() {
  $('saveRevision').onclick = async e => {
    const button = e.currentTarget;
    button.disabled = true;
    try {
      await saveRevision(editingRow, {
        fields: [...$('editFields').querySelectorAll('textarea')].map(el => el.value)
      });
    } finally {
      button.disabled = false;
    }
  };
}
