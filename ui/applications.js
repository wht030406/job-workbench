import { api } from './api.js';
import { $, external, html, notice, num } from './dom.js';
import { busy, choose, isRecord, loadQueue, pending, queue, ready, removable } from './queue.js';
import { initAssist, startAssist } from './assist.js';
import { canGenerate, canUpdate, generateButton, generateResumes, initRevisions, previewResume, queueNote, showRevision, uploadRevision } from './resumes.js';

let clearCodes = [],
  clearing = false;
let resolving = null;
let frozen = {};

function revisionButtons(row) {
  if (row.status === '待核实' && row.attempt) return '<button class="primary" data-resolve="' + html(row.code) + '">核实投递结果</button>';
  const canAssist = row.selected && row.version && row.resume_engine === 'Resume Matcher' && row.channel === '北森网申' && row.template_id !== 'uploaded-pdf' && ['可预览', '需处理'].includes(row.status);
  const assist = canAssist ? '<button class="primary" data-assist="' + html(row.code) + '">' + (row.assisting ? '继续智能填表' : '智能填表') + '</button>' : '';
  if (row.status === '需处理' || row.assisting) return assist;
  if (!row.selected || !row.version || row.status !== '可预览' || row.resume_engine !== 'Resume Matcher') return '';
  const code = html(row.code);
  return assist + (row.template_id === 'uploaded-pdf' ? '' : '<button data-edit="' + code + '">在线修改正文</button>') +
    '<button data-upload="' + code + '">上传终稿 PDF</button>' + (ready(row) ? '<button data-send="' + code +
    '">投递此岗</button>' : '');
}

function queueCard(r) {
  const base = '/api/file/' + r.code + '/' + r.version;
  return '<div class="queueitem"><span class="status">' + html(r.status) + '</span><h3>' + html(r.title) + '</h3><div>' +
    html(r.company) + '　<span class="muted">' + r.code + '</span></div>' + queueNote(r) + (r.channel ? '<p>渠道　' +
    html(r.channel) + '　' + html(r.recipient) + '</p>' : '') + (r.subject && r.recipient ? '<p>邮件主题　' + html(r.subject) +
    '</p>' : '') + (r.receipt ? '<p>回执　' + html(r.receipt) + '</p>' : '') + '<div class="cardfoot">' +
    (r.version ? '<button data-pages="' + r.pages + '" data-pdf="' + base + '/pdf">预览 PDF</button>' +
    (r.template_id === 'uploaded-pdf' ? '' : '<a href="' + base + '/docx">Word 编辑副本</a>') : '') + revisionButtons(r) +
    (!r.assisting && r.version && r.template_id !== 'uploaded-pdf' && r.resume_engine === 'Resume Matcher' && !busy.includes(r.status) ? '<button data-template-job="' +
    html(r.code) + '">更换 PDF 模板</button>' : '') +
    external(r.target_url || r.url, r.status === '需处理' || r.channel === '原文办理' ? '继续办理 ↗' : '招聘原文 ↗') +
    (removable(r) ? '<button data-remove="' + r.code + '">移除</button>' : '') + '<button data-timeline="' + html(r.code) + '">时间轴</button>' +
    (isRecord(r) ? '' : generateButton(r)) +
    '</div></div>';
}

async function showTimeline(code){
 const row=queue.find(r=>r.code===code)
 $('timelineTitle').textContent=row?row.company+' · '+row.title:code
 $('timelineBody').innerHTML='<p class="muted">正在读取时间轴…</p>'
 $('timeline').showModal()
 try{
  const data=await api('timeline/'+code+'?limit=50')
  $('timelineBody').innerHTML=data.rows.length?'<ol class="timeline">'+data.rows.map(e=>'<li><time>'+html(e.display_time||e.recorded_at)+'</time><span>'+html(e.summary)+'</span><small>'+html(e.source_label||e.source)+(e.kind==='migration'?'　启用时间轴前的状态快照':'')+(e.payload?.reason?'　'+html(e.payload.reason):'')+'</small></li>').join('')+'</ol>':'<p class="empty">暂无事件记录。</p>'
 }catch(error){$('timelineBody').innerHTML='<p class="muted">读取失败。'+html(error.message)+'</p>'}
}

export function renderHistory() {
  const cards = queue.filter(isRecord).map(queueCard).join('');
  $('historyRows').innerHTML = cards || '<p class="empty">暂无投递记录。开始投递后，可在这里查看进度。</p>';
}

export function renderQueue() {
  const cards = queue.filter(pending).map(queueCard).join('');
  $('qrows').innerHTML = cards || '<p class="empty">暂无待投递岗位，可在岗位广场勾选职位。</p>';
  $('clearQueue').disabled = clearing || !queue.some(removable);
  $('generate').disabled = !queue.some(canGenerate);
  $('submit').disabled = !queue.some(ready);
}

async function resolveResult(result) {
  if (!resolving) return;
  const body = {
    ...resolving,
    result
  };
  resolving = null;
  $('resolveDialog').close();
  try {
    const data = await api('queue/resolve', body);
    notice(result === 'sent' ? '已记录人工核实结果：' + data.status : '已移回待投递，未重新提交。');
  } catch (error) {
    notice(error.message);
  } finally {
    await loadQueue();
  }
}

function confirmRows(rows) {
  frozen = Object.fromEntries(rows.map(r => [r.code, r.version]));
  $('confirmRows').innerHTML = rows.map(r => '<p><b>' + html(r.company) + '　' + html(r.title) + '</b><br>' +
    html(r.channel) + '　' + html(r.recipient) + '　<a target="_blank" rel="noopener" href="/api/file/' + r.code + '/' +
    r.version + '/pdf">核对投递附件 PDF</a>　' + html(r.version.slice(0, 8)) + '</p>').join('');
  $('confirm').showModal();
}

export function initApplications(openTemplates) {
  initAssist();
  initRevisions();
  $('clearQueue').onclick = () => {
    clearCodes = queue.filter(removable).map(r => r.code);
    if (!clearCodes.length || clearing) return;
    $('clearInfo').textContent = '将从待投递列表移除 ' + num(clearCodes.length) + ' 个岗位。之后可以在岗位广场重新勾选。';
    $('clearDialog').showModal();
  };
  $('clearGo').onclick = async () => {
    if (clearing || !clearCodes.length) return;
    clearing = true;
    $('clearQueue').disabled = true;
    $('clearDialog').close();
    try {
      const {
        removed
      } = await api('queue/clear', {
        codes: clearCodes
      });
      notice('已移除 ' + num(removed) + ' 个岗位。' + (removed < clearCodes.length ? '状态已变化的岗位已跳过。' : ''));
    } catch (error) {
      notice(error.message);
    } finally {
      clearCodes = [];
      clearing = false;
      await loadQueue();
    }
  };
  $('historyRows').onclick = e => {
    if (e.target.dataset.timeline) return showTimeline(e.target.dataset.timeline);
    if (!e.target.dataset.resolve) return previewResume(e);
    const row = queue.find(r => r.code === e.target.dataset.resolve && r.status === '待核实');
    if (!row?.attempt) return;
    resolving = {
      code: row.code,
      attempt: row.attempt
    };
    $('resolveTarget').textContent = row.company + ' · ' + row.title;
    const email = row.channel === '招聘邮箱';
    $('resolveInfo').textContent = email ? '请先在发件邮箱核对已发送记录和收件人。' : '请先在招聘官网的申请记录中核对岗位和提交时间。';
    $('markSent').textContent = email ? '确认已发送' : '确认已提交';
    $('resolveDialog').showModal();
  };
  $('markSent').onclick = () => resolveResult('sent');
  $('markMissing').onclick = () => resolveResult('not_sent');
  $('qrows').onclick = e => {
    if (e.target.dataset.timeline) return showTimeline(e.target.dataset.timeline);
    if (e.target.dataset.assist) return startAssist(e.target.dataset.assist);
    const {
      edit,
      upload,
      send
    } = e.target.dataset;
    if (edit || upload || send) {
      const row = queue.find(r => r.code === (edit || upload || send));
      if (!row) return;
      if (edit) showRevision(row);
      else if (upload) uploadRevision(row);
      else if (ready(row)) confirmRows([row]);
      return;
    }
    if (e.target.dataset.generateJob) {
      const row = queue.find(item => item.code === e.target.dataset.generateJob);
      if (row && (canGenerate(row) || canUpdate(row))) {
        e.target.disabled = true;
        generateResumes([row], canUpdate(row)).catch(error => {
          notice(error.message);
          renderQueue();
        });
      }
      return;
    }
    if (e.target.dataset.templateJob) {
      openTemplates(e.target.dataset.templateJob);
      return;
    }
    if (e.target.dataset.pdf) return previewResume(e);
    if (e.target.dataset.remove) choose(e.target.dataset.remove, false);
  };
  $('generate').onclick = () => generateResumes(queue);
  $('submit').onclick = () => confirmRows(queue.filter(ready));
  $('confirmGo').onclick = async () => {
    $('confirm').close();
    const d = await api('batch/submit', {
      items: frozen
    });
    notice('已开始处理 ' + d.queued + ' 个岗位，可在「投递记录」查看进度。');
    await loadQueue();
  };
}
