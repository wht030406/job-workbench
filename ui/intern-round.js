const notice = document.getElementById('notice')
try {
  const [meta, queue] = await Promise.all(
    ['/api/meta', '/api/queue'].map(async path => {
      const response = await fetch(path)
      if (!response.ok) throw new Error('工作台读取失败，请刷新重试。')
      return response.json()
    })
  )
  const items = new Map(queue.rows.map(row => [row.code, row]))
  for (const box of document.querySelectorAll('input[type=checkbox]')) {
    const item = items.get(box.value)
    box.checked = Boolean(item?.selected)
    box.disabled = ['生成中','投递中','已提交','邮件已发送','待核实','已送达','已查看','笔试','面试','offer','拒信'].includes(item?.status)
    box.onchange = async () => {
      box.disabled = true
      try {
        const response = await fetch('/api/select', {
          method: 'POST',
          headers: {'Content-Type':'application/json','X-Workbench':meta.token},
          body: JSON.stringify({code: box.value, selected: box.checked})
        })
        if (!response.ok) throw new Error('保存失败，请刷新核实。')
        notice.textContent = box.checked ? '已加入待投递。' : '已移出待投递。'
      } catch (error) {
        box.checked = !box.checked
        notice.textContent = error.message
      } finally {
        box.disabled = false
      }
    }
  }
} catch (error) {
  notice.textContent = '请通过本机求职工作台打开此页并刷新。'
}
