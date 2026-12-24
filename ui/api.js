let token;

export async function loadMeta() {
  const meta = await api('meta');
  token = meta.token;
  return meta;
}

export async function api(path, body) {
  const opt = body === undefined ? {} : {
    method: 'POST',
    headers: {
      'X-Workbench': token
    },
    body
  };
  if (body !== undefined && !(body instanceof FormData)) {
    opt.headers['Content-Type'] = 'application/json';
    opt.body = JSON.stringify(body);
  }
  let r = await fetch('/api/' + path, opt);
  if (path === 'select' && r.status === 403) {
    const fresh = await api('meta');
    if (fresh.token !== opt.headers['X-Workbench']) {
      token = fresh.token;
      opt.headers['X-Workbench'] = fresh.token;
      r = await fetch('/api/select', opt);
    }
    if (r.status === 403) throw new Error('工作台无法验证本次勾选，请刷新页面后重试。');
  }
  const data = await r.json();
  if (!r.ok) throw new Error(data.error || '请求失败');
  return data;
}
