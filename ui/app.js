import { loadMeta } from './api.js';
import { $, notice } from './dom.js';
import { initBrowse, searchSavedPage, syncSelection } from './browse.js';
import { isRecord, loadQueue, onQueueChange, pending, queue } from './queue.js';
import { initApplications, renderHistory, renderQueue } from './applications.js';
import { initTemplates, loadTemplates, setTemplateJob } from './templates.js';
import { initProfile, loadProfile } from './profile.js';
import { loadRules, loadReminderCount } from './rules.js';
import { loadMailflow } from './mailflow.js';
import { loadProgress } from './progress.js';

let tab = 'browse';
const tabs = ['browse', 'queue', 'history', 'templates', 'profile', 'rules', 'mailflow', 'progress'];
const showsApplications = () => tab === 'queue' || tab === 'history';

function syncCounts() {
  const count = queue.filter(pending).length;
  $('historyCount').textContent = queue.filter(isRecord).length;
  $('navCount').textContent = $('trayCount').textContent = count;
  $('tray').hidden = !count || tab !== 'browse';
  syncSelection();
}

async function switchTab(value) {
  if (value.startsWith('profile/')) value = 'profile';
  if (!tabs.includes(value)) value = 'browse';
  tab = value;
  for (const k of tabs) $(k).hidden = k !== value;
  document.querySelectorAll('nav button').forEach(el => el.classList.toggle('current', el.dataset.tab === value));
  syncCounts();
  if (showsApplications()) await loadQueue();
  if (value === 'profile') await loadProfile();
  if (value === 'rules') await loadRules();
  if (value === 'mailflow') await loadMailflow();
  if (value === 'progress') await loadProgress();
  if (value === 'templates') await loadTemplates();
}

function openTab(value) {
  if (location.hash === '#' + value) return switchTab(value);
  location.hash = value;
}

window.addEventListener('unhandledrejection', e => {
  notice(e.reason?.message || String(e.reason));
  console.error(e.reason);
});
window.addEventListener('hashchange', () => switchTab(location.hash.slice(1)));
document.querySelectorAll('[data-tab]').forEach(el => el.onclick = () => {
  if (el.dataset.tab === 'templates') setTemplateJob('');
  openTab(el.dataset.tab);
});
document.querySelectorAll('dialog .close').forEach(el => el.onclick = () => el.closest('dialog').close());

onQueueChange(() => {
  syncCounts();
  if (tab === 'queue') renderQueue();
  if (tab === 'history') renderHistory();
});

initApplications(code => {
  setTemplateJob(code);
  openTab('templates');
});
initTemplates(openTab);
initProfile();
$('reminderBell').onclick = () => openTab('rules');
initBrowse(await loadMeta());
await loadQueue();
await searchSavedPage();
if (location.hash) await switchTab(location.hash.slice(1));
setInterval(() => {
  if (showsApplications() && !document.hidden) loadQueue();
}, 3500);

await loadReminderCount();
setInterval(() => {
  if (document.hidden) return;
  loadReminderCount();
  if (tab === 'mailflow' && !$('mailflow').querySelector('input:focus') && !$('mailboxForm').elements.password.value) loadMailflow();
  if (tab === 'progress' && !$('progress').querySelector('select:focus')) loadProgress();
}, 60000);
