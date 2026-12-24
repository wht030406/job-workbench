import { api } from './api.js';
import { $, notice } from './dom.js';
import { busy, loadQueue, queue } from './queue.js';

let templateCatalog,
  templateChoice = '',
  templateJob = '',
  templateSaving = false;

export function setTemplateJob(code) {
  templateJob = code;
}

export async function loadTemplates() {
  $('templateNote').textContent = '正在读取样稿…';
  $('templateActions').hidden = true;
  try {
    const [catalog] = await Promise.all([api('templates'), loadQueue()]);
    templateCatalog = catalog;
    if (!catalog.templates.some(t => t.id === templateChoice)) templateChoice = catalog.templates.find(t => t.id === catalog.default_template)?.id || catalog.templates[0]?.id || '';
    drawTemplates();
  } catch (error) {
    $('templateGrid').replaceChildren();
    $('templateNote').textContent = '读取模板失败。' + error.message;
  }
}

function drawTemplates() {
  const catalog = templateCatalog;
  const choice = catalog.templates.find(t => t.id === templateChoice);
  const target = queue.find(r => r.code === templateJob);
  $('templateGrid').replaceChildren();
  for (const t of catalog.templates) {
    const card = document.createElement('article');
    card.className = 'template-card';
    card.classList.toggle('chosen-template', t.id === templateChoice);
    const label = document.createElement('label');
    const radio = document.createElement('input');
    radio.type = 'radio';
    radio.name = 'pdf-template';
    radio.value = t.id;
    radio.checked = t.id === templateChoice;
    radio.disabled = templateSaving;
    radio.onchange = () => {
      templateChoice = t.id;
      drawTemplates();
      document.querySelector('#templateGrid input:checked')?.focus();
    };
    const caption = document.createElement('span');
    caption.textContent = t.label;
    const img = document.createElement('img');
    img.alt = t.label + '模板首页预览';
    img.loading = 'lazy';
    img.src = t.preview;
    label.append(img, radio, caption);
    card.append(label);
    const footer = document.createElement('div');
    footer.className = 'template-foot';
    const current = document.createElement('small');
    current.textContent = [t.id === catalog.default_template ? '默认模板' : '', t.pages ? t.pages + ' 页' : ''].filter(Boolean).join(' · ');
    const pdf = document.createElement('a');
    pdf.href = t.pdf;
    pdf.target = '_blank';
    pdf.rel = 'noopener';
    pdf.textContent = '打开样稿 PDF ↗';
    footer.append(current, pdf);
    card.append(footer);
    $('templateGrid').append(card);
  }
  $('templateActions').hidden = !choice;
  if (!choice) {
    $('templateNote').textContent = '暂无可选样稿。';
    return;
  }
  $('templateChoice').textContent = choice.label;
  $('templateTarget').textContent = target ? target.company + ' · ' + target.title : '';
  $('setDefault').disabled = templateSaving || choice.id === catalog.default_template;
  $('setDefault').textContent = choice.id === catalog.default_template ? '当前默认模板' : '设为默认模板';
  $('applyTemplate').disabled = templateSaving || !target?.version || target.resume_engine !== 'Resume Matcher' || busy.includes(target.status);
  $('applyTemplate').hidden = !target;
  $('applyTemplate').textContent = templateSaving ? '正在保存…' : '用于这份岗位简历';
  $('templateNote').textContent = '投递使用所选模板的 PDF。Word 文件供编辑正文。';
}

export function initTemplates(openTab) {
  $('setDefault').onclick = async () => {
    templateSaving = true;
    drawTemplates();
    try {
      await api('template/default', {
        template: templateChoice
      });
      templateCatalog.default_template = templateChoice;
      notice('已设为新生成简历的默认模板');
    } finally {
      templateSaving = false;
      drawTemplates();
    }
  };
  $('applyTemplate').onclick = async () => {
    const row = queue.find(r => r.code === templateJob);
    if (!row?.version || templateSaving) return;
    templateSaving = true;
    drawTemplates();
    try {
      await api('template/apply', {
        code: row.code,
        version: row.version,
        template: templateChoice
      });
      await loadQueue();
      notice('PDF 模板已更新，可在待投递中预览。');
      openTab('queue');
    } finally {
      templateSaving = false;
      drawTemplates();
    }
  };
}
