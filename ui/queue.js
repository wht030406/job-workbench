import { api } from './api.js';
import { notice } from './dom.js';

export let queue = [];
export let typicalSeconds = null;
let queueRequest = 0;
const tracking = ['已提交', '投递中', '邮件已发送', '待核实','已送达','已查看','笔试','面试','offer','拒信'];
export const busy = [...tracking, '生成中'];
export const isRecord = row => tracking.includes(row.status);
export const pending = row => row.selected && !isRecord(row);
export const removable = row => !row.assisting && row.selected && !busy.includes(row.status);
export const ready = r => !r.assisting && r.selected && r.version && r.resume_engine === 'Resume Matcher' && ['可预览', '需处理'].includes(r.status) && ['北森网申', '招聘邮箱'].includes(r.channel);
export const selected = code => queue.some(r => r.code === code && r.selected);

// Keep the last successful snapshot while a refresh is pending.
const changes = new EventTarget();

export function onQueueChange(handler) {
  changes.addEventListener('change', handler);
}

export async function loadQueue() {
  const request = ++queueRequest;
  const data = await api('queue');
  if (request !== queueRequest) return;
  typicalSeconds = data.typical_seconds;
  queue = data.rows.map(row => ({
    ...row,
    assisting: row.code === data.assisting
  }));
  changes.dispatchEvent(new Event('change'));
}

export async function choose(code, on) {
  try {
    await api('select', {
      code,
      selected: on
    });
    await loadQueue();
    return true;
  } catch (error) {
    notice(error.message);
    return false;
  }
}
