import { api } from './api.js';
import { $, html, notice, num } from './dom.js';

let materialGroups = [];

function libraryUrl(category, project) {
  return ['#profile', category, project].filter(Boolean).map((v, i) => i ? encodeURIComponent(v) : v).join('/');
}

function librarySelection() {
  const parts = location.hash.split('/').slice(1).map(v => decodeURIComponent(v));
  const group = materialGroups.find(g => g.name === parts[0]);
  return {
    group,
    project: group?.projects.find(p => p.name === parts[1])
  };
}

function showLibrary() {
  const {
    group,
    project
  } = librarySelection();
  const trail = ['<a href="#profile">全部分类</a>'];
  if (group) trail.push('<a href="' + libraryUrl(group.name) + '">' + html(group.name) + '</a>');
  if (project) trail.push('<b>' + html(project.name) + '</b>');
  $('materialTrail').innerHTML = trail.join(' <span aria-hidden="true"> / </span> ');
  $('pickMaterial').textContent = project ? '添加到此项目' : group ? '添加到此分类' : '添加待归类材料';
  const list = $('files');
  if (!group) {
    list.className = 'category-grid';
    list.innerHTML = materialGroups.map(g => '<a class="category-card" href="' + libraryUrl(g.name) +
      '"><i class="folder-icon" aria-hidden="true"></i><strong>' + html(g.name) + '</strong><small>' +
      num(g.projects.length) + ' 个条目 · ' + num(g.count) + ' 份材料</small></a>').join('');
    return;
  }
  list.className = 'material-list';
  if (!project) {
    list.innerHTML = group.projects.map(p => '<a class="project-row" href="' + libraryUrl(group.name, p.name) +
      '"><strong>' + html(p.name) + '</strong><small>' + html(p.note) + '</small><span>' + num(p.files.length +
      p.references.length) + ' 份材料 ›</span></a>').join('');
    return;
  }
  function fileLink(f, label) {
    const directory = (f.path || '').split('/').slice(0, -1).join('/').replace('个人材料/原始资料/' + group.name + '/' + project.name, '').replace(/^\//, '');
    return '<a class="file-row" href="/api/materials/file/' + encodeURIComponent(f.id) + '" download><strong>' +
      html(f.name) + '</strong><small>' + html(directory) + '</small><span>' + html(label) + '</span></a>';
  }
  list.innerHTML = '<p class="muted">' + html(project.note) + '</p>' +
    project.files.map(f => fileLink(f, num(Math.ceil(f.size / 1024)) + ' KB · 下载')).join('') +
    project.references.map(f => fileLink(f, '来源简历 · 下载')).join('');
}

export async function loadProfile() {
  const data = await api('materials');
  materialGroups = data.groups;
  showLibrary();
  $('mailStatus').textContent = data.sender ? '已配置 ' + data.sender : '配置本人邮箱后，可向原文明示的招聘邮箱投递。';
}

export function initProfile() {
  $('pickMaterial').onclick = () => $('upload').click();
  $('upload').onchange = async e => {
    const {
      group,
      project
    } = librarySelection();
    try {
      for (const f of e.target.files) {
        const body = new FormData();
        body.set('file', f);
        if (group) body.set('category', group.name);
        if (project) body.set('project', project.name);
        await api('materials', body);
      }
      notice('材料已保存');
    } finally {
      e.target.value = '';
      await loadProfile();
    }
  };
  $('mail').onsubmit = async e => {
    e.preventDefault();
    await api('mail', Object.fromEntries(new FormData(e.target)));
    e.target.elements.password.value = '';
    await loadProfile();
    notice('发件设置已保存');
  };
}
