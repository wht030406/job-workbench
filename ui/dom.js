export const $ = id => document.getElementById(id);
export const html = s => String(s ?? '').replace(/[&<>"']/g, c => ({
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;'
})[c]);
export const num = n => Number(n).toLocaleString('zh-CN');
const url = s => /^https?:\/\//i.test(s || '') ? html(s) : '#';
export const external = (s, label) => '<a href="' + url(s) + '" target="_blank" rel="noopener noreferrer">' + html(label) + '</a>';

export function notice(message) {
  $('toast').textContent = message;
  $('toast').hidden = false;
  clearTimeout(notice.timer);
  notice.timer = setTimeout(() => $('toast').hidden = true, 4500);
}
