const $ = id => document.getElementById(id)
const html = s => String(s ?? '').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const num = n => Number(n).toLocaleString('zh-CN')
const url = s => /^https?:\/\//i.test(s||'') ? html(s) : '#'
const external = (s,label) => '<a href="'+url(s)+'" target="_blank" rel="noopener noreferrer">'+html(label)+'</a>'
let meta,queue=[],result={rows:[],page:1,total:0},current=null,tab='browse',filters=new URLSearchParams(localStorage.getItem('job-filter')||''),serial=0,detailRequest=0,frozen={}
if(filters.has('q')){
 filters.delete('q')
 filters.delete('page')
}
$('query').value=''
const tracking = ['已提交','投递中','邮件已发送','待核实']
const busy = [...tracking,'生成中']
const pending = row => row.selected && !tracking.includes(row.status)
const removable = row => row.selected && !busy.includes(row.status)
function notice(message){$('toast').textContent=message;$('toast').hidden=false;clearTimeout(notice.timer);notice.timer=setTimeout(()=>$('toast').hidden=true,4500)}
window.addEventListener('unhandledrejection',e=>{notice(e.reason?.message||String(e.reason));console.error(e.reason)})
async function api(path,body){
 const opt=body===undefined?{}:{method:'POST',headers:{'X-Workbench':meta.token},body}
 if(body!==undefined && !(body instanceof FormData)){opt.headers['Content-Type']='application/json';opt.body=JSON.stringify(body)}
 let r=await fetch('/api/'+path,opt)
 if(path==='select' && r.status===403){
  const fresh=await api('meta')
  if(fresh.token!==opt.headers['X-Workbench']){
   meta.token=fresh.token
   opt.headers['X-Workbench']=fresh.token
   r=await fetch('/api/select',opt)
  }
  if(r.status===403) throw new Error('工作台无法验证本次勾选，请刷新页面后重试。')
 }
 const data=await r.json()
 if(!r.ok) throw new Error(data.error||'请求失败')
 return data
}
const selected=code=>queue.some(r=>r.code===code&&r.selected)
function syncCounts(){
 const count=queue.filter(pending).length
 $('navCount').textContent=$('trayCount').textContent=count;$('tray').hidden=!count||tab!=='browse'
 document.querySelectorAll('[data-check]').forEach(el=>el.checked=selected(el.dataset.check))
 if($('detailSelect')) $('detailSelect').textContent=selected(current?.code)?'移出待投递':'＋ 加入待投递'
}
let typicalSeconds=null,queueRequest=0
async function loadQueue(){
 const request=++queueRequest
 const data=await api('queue')
 if(request!==queueRequest)return
 typicalSeconds=data.typical_seconds
 queue=data.rows;syncCounts();if(tab==='queue') renderQueue()
}
async function choose(code,on){
 try{await api('select',{code,selected:on});await loadQueue()}
 catch(error){syncCounts();notice(error.message)}
}
function listRows(){
 $('count').textContent='岗位列表　'+num(result.total)
 $('page').textContent=result.page+' / '+Math.max(1,Math.ceil(result.total/20))
 $('prev').disabled=result.page===1;$('next').disabled=result.page*20>=result.total
 $('rows').innerHTML=result.rows.map(r=>'<div class="jobrow" data-code="'+r.code+'"><input aria-label="勾选 '+html(r.title)+'" type="checkbox" data-check="'+r.code+'" '+(selected(r.code)?'checked':'')+'><div class="rowbody"><div class="rowtitle" role="button" tabindex="0">'+html(r.title)+'</div><small>'+html(r.company)+'　'+html(r.city)+'</small><div class="tags">'+[r.kind,r.category,r.size].map(x=>'<span class="tag">'+html(x)+'</span>').join('')+(r.low!=null?'<span class="price">'+html(r.pay)+'</span>':'')+(r.eligibility?'<span class="tag eligibility'+(r.eligibility.status==='不符合'?' bad':'')+'" title="'+html(r.eligibility.reason||'')+'">'+html(r.eligibility.status)+'</span>':'')+'</div><small>'+html(r.low==null?'薪资未披露　':'')+'截止 '+html(r.deadline||'未披露')+'</small></div></div>').join('')||'<p class="empty">没有符合条件的岗位，可调整地区或清空筛选。</p>'
 $('rows').scrollTop=0
}
function chips(){
 const names={currency:'币种',period:'周期',since:'发布自',until:'截止前',min:'薪资下限',known:'薪资已披露',eligibility:'毕业资格'}
 const entries=[...filters].filter(([k])=>!['region','order','page','q','currency','period'].includes(k))
 $('chips').innerHTML=entries.map(([k,v])=>'<button data-chip="'+html(k)+'" data-value="'+html(v)+'">'+html(k==='known'?names.known:(names[k]?names[k]+' ':'')+v)+' ×</button>').join(' ')
 document.querySelectorAll('[data-region]').forEach(el=>el.classList.toggle('active',el.dataset.region===(filters.get('region')||'')))
 $('order').value=filters.get('order')||'recent'
}
async function search(page=1){
 const degrees=filters.getAll('degree')
 filters.delete('degree')
 for(const degree of new Set(degrees.map(v=>meta.degree_aliases?.[v]||v)))filters.append('degree',degree)
 const call=++serial
 const keyword=$('query').value.trim()
 filters.set('page',keyword ? 1 : page)
 localStorage.setItem('job-filter',filters)
 chips()
 const request=new URLSearchParams(filters)
 request.set('page',page)
 if(keyword)request.set('q',keyword)
 const data=await api('jobs?'+request)
 if(call!==serial)return
 result=data;listRows()
 if(data.rows.length) await show(data.rows[0].code,false)
 else {detailRequest++;current=null;$('detail').innerHTML='<p class="empty">暂无可预览岗位。</p>'}
}
async function show(code,mobile=true){
 const call=++detailRequest
 if(mobile) document.querySelector('.split').classList.add('reading')
 document.querySelectorAll('.jobrow').forEach(el=>el.classList.toggle('chosen',el.dataset.code===code))
 const j=await api('job/'+code);if(call!==detailRequest)return
 current=j
 const facts=[['公司规模',j.size],['工作地点',j.city],['招聘类型',j.kind],['薪资',j.pay],['学历要求',j.degree],['毕业届次',j.graduation],['截止日期',j.deadline]]
 const source={seek:'JobSpy · Jobsdb',indeed:'JobSpy · Indeed',linkedin:'JobSpy · LinkedIn',opencli_boss:'OpenCLI · BOSS 直聘',opencli_51job:'OpenCLI · 前程无忧',opencli_zhaopin:'OpenCLI · 智联招聘',opencli_liepin:'OpenCLI · 猎聘',opencli_nowcoder:'OpenCLI · 牛客',opencli_shixiseng:'OpenCLI · 实习僧',job_radar:'job_radar · 招聘快照'}[j.source]||j.source
 $('detail').innerHTML='<button class="back">‹ 返回列表</button><div class="detailtop"><span class="tile">'+html(j.company.slice(0,1))+'</span><div class="byline"><b>'+html(j.company)+'</b><small>'+html(j.region)+'　/　'+html(j.category)+'　/　'+html(source)+'</small></div></div><h2>'+html(j.title)+'</h2><div class="detailActions"><button id="detailSelect" class="primary"></button>'+external(j.url,'查看招聘原文 ↗')+'</div><dl class="facts">'+facts.map(([k,v])=>'<div><dt>'+k+'</dt><dd>'+html(v||'未披露')+'</dd></div>').join('')+'</dl><h3>职位介绍</h3><div class="raw">'+html(j.description||'来源未收录岗位正文，可打开招聘原文查看。')+'</div><h3>来源与记录</h3><div class="source">'+html(j.scope||'招聘来源')+'　'+html(source)+'　'+external(j.url,j.host)+'<br>发布 '+html(j.posted||'未披露')+'　·　收录 '+html(j.first)+'　·　最近观测 '+html(j.observed||'未知')+'<br>职类依据岗位标题与来源分类整理。大陆薪资未注明币种时按人民币展示。<br>申请渠道　'+html(j.channel)+'　'+html(j.recipient)+'</div>'
 if(j.sources?.length>1){
   const links=document.createElement('p')
   links.innerHTML='收录来源　'+j.sources.map(s=>external(s.url,s.platform||s.source||s.url)).join(' · ')
   $('detail').querySelector('.source').append(links)
 }
 const evidence=j.size_info
 if(evidence){
   const note=document.createElement('p')
   note.className='srcmeta'
   const count=evidence.scope.includes('下限')?'至少 '+num(evidence.employees):num(evidence.employees)
   note.innerHTML=html(evidence.scope)+'　'+count+' 人　'+external(evidence.evidence,'人数来源 ↗')+'　资料核对 '+html(evidence.checked)
   $('detail').querySelector('.facts').after(note)
 }
 const verdict=j.eligibility
 if(verdict){
  const note=document.createElement('p')
  note.className='srcmeta'
  note.innerHTML='毕业资格　'+html(verdict.status)+'　'+html(verdict.reason)+(verdict.source_url?'　'+external(verdict.source_url,'规则来源 ↗'):'')+(verdict.observed_at?'　核对 '+html(verdict.observed_at.slice(0,10)):'')
  $('detail').querySelector('.facts').after(note)
 }
 $('detail').scrollTop=0;syncCounts()
 $('detailSelect').onclick=()=>choose(code,!selected(code))
 document.querySelector('.back').onclick=()=>document.querySelector('.split').classList.remove('reading')
}
$('rows').onclick=e=>{const el=e.target.closest('[data-code]');if(el && !e.target.matches('input')) show(el.dataset.code)}
$('rows').onkeydown=e=>{if(e.key==='Enter'&&e.target.classList.contains('rowtitle'))show(e.target.closest('[data-code]').dataset.code)}
$('rows').onchange=e=>{if(e.target.dataset.check)choose(e.target.dataset.check,e.target.checked)}
$('prev').onclick=()=>search(result.page-1);$('next').onclick=()=>search(result.page+1)
$('searchGo').onclick=()=>search()
$('query').onkeydown=e=>{if(e.key==='Enter')$('searchGo').click()}
$('order').onchange=e=>{filters.set('order',e.target.value);search()}
$('regions').onclick=e=>{if('region'in e.target.dataset){filters.delete('region');if(e.target.dataset.region)filters.set('region',e.target.dataset.region);search()}}
$('chips').onclick=e=>{if(e.target.dataset.chip){filters.delete(e.target.dataset.chip,e.target.dataset.value);search()}}
function filterDialog(){
 const labels={size:'公司规模',category:'岗位方向',kind:'招聘类型',degree:'岗位最低学历要求',graduation:'毕业届次'}
 $('facets').innerHTML=['size','kind','category','degree','graduation'].map(k=>'<h3>'+labels[k]+'</h3>'+(k==='size'?'<p class="muted">'+html(meta.size_rule)+'</p>':'')+'<div class="checks">'+meta.facets[k].map(v=>'<label><input name="'+k+'" type="checkbox" value="'+html(v)+'" '+(filters.getAll(k).includes(v)?'checked':'')+'>'+html(v)+'</label>').join('')+'</div>').join('')
 const form=$('filterForm')
 for(const key of ['city','min','since','until'])form.elements[key].value=filters.get(key)||''
 form.elements.currency.value=filters.get('currency')||'CNY';form.elements.period.value=filters.get('period')||'monthly';form.elements.known.checked=filters.has('known');form.elements.eligibility.value=filters.get('eligibility')||''
 $('filters').showModal()
}
function readForm(){
 const next=new URLSearchParams()
 for(const k of ['region','order']) if(filters.get(k))next.set(k,filters.get(k))
 for(const [k,v] of new FormData($('filterForm'))) if(v)next.append(k,v)
 return next
}
$('openFilters').onclick=filterDialog
$('filterForm').onsubmit=e=>{e.preventDefault();filters=readForm();$('filters').close();search()}
$('reset').onclick=()=>{filters=new URLSearchParams();$('query').value='';$('filters').close();search()}
const presets=()=>JSON.parse(localStorage.getItem('job-presets')||'[]')
$('saveFilter').onclick=()=>{const name=prompt('为这个筛选组合起个名字');if(!name?.trim())return;const p=presets().filter(x=>x.name!==name);const saved=readForm();if($('query').value.trim())saved.set('q',$('query').value.trim());p.push({name,query:saved.toString()});localStorage.setItem('job-presets',JSON.stringify(p));notice('筛选组合已保存')}
$('saved').onclick=()=>{const p=presets();$('savedRows').innerHTML=p.map((s,i)=>'<button data-preset="'+i+'">'+html(s.name)+'</button>').join(' ')||'<p class="muted">在筛选条件中点「保存组合」即可添加。</p>';$('savedBox').showModal()}
$('savedRows').onclick=e=>{if('preset'in e.target.dataset){filters=new URLSearchParams(presets()[e.target.dataset.preset].query);$('query').value=filters.get('q')||'';filters.delete('q');$('savedBox').close();search()}}
let templateCatalog, templateChoice='', templateJob='', templateSaving=false
async function switchTab(value){
 if(value.startsWith('profile/')) value='profile'
 const tabs=['browse','queue','templates','profile','rules','mailflow','progress']
 if(!tabs.includes(value)) value='browse'
 tab=value;for(const k of tabs)$(k).hidden=k!==value
 document.querySelectorAll('nav button').forEach(el=>el.classList.toggle('current',el.dataset.tab===value))
 syncCounts();if(value==='queue')await loadQueue();if(value==='profile')await loadProfile();if(value==='templates')await loadTemplates();if(value==='rules')await loadRules();if(value==='mailflow')await loadMailflow();if(value==='progress')await loadProgress()
}
function openTab(value){
 if(location.hash==='#'+value) return switchTab(value)
 location.hash=value
}
window.addEventListener('hashchange',()=>switchTab(location.hash.slice(1)))
document.querySelectorAll('[data-tab]').forEach(el=>el.onclick=()=>{
 if(el.dataset.tab==='templates') templateJob=''
 openTab(el.dataset.tab)
})
document.querySelectorAll('dialog .close').forEach(el=>el.onclick=()=>el.closest('dialog').close())
const canGenerate = row => row.selected && !busy.includes(row.status) && !(row.version && row.status==='可预览')
const canUpdate = row => row.selected && row.version && row.status==='可预览'
const cliFailed = row => row.status==='需处理' && !row.version && row.note?.startsWith('未找到 Codex CLI')
function generateButton(row){
 const label = cliFailed(row) ? '重试生成简历' : row.status==='生成中' ? '生成中…' : row.version && row.status==='可预览' ? '更新简历' : '生成简历'
 return '<button class="primary generate-job" data-generate-job="'+html(row.code)+'" '+(canGenerate(row)||canUpdate(row)?'':'disabled')+'>'+label+'</button>'
}
async function generateResumes(rows, update=false){
 const items=Object.fromEntries(rows.filter(update ? canUpdate : canGenerate).map(row=>[row.code,row.version]))
 if(!Object.keys(items).length) return
 const result=await api(update ? 'batch/regenerate' : 'batch/generate',{items})
 notice(result.queued ? '已排入 '+result.queued+' 个生成任务' : '岗位状态已更新，请查看当前进度。')
 await loadQueue()
}
function queueNote(row){
 const time=html(row.stamp?.replace('T',' ')||'')
 if(row.status==='生成中'){
  const stage=html(row.note||'任务已接收，正在生成简历')
  const percent=Number(row.generation_percent)||0
  const elapsed=Math.max(0,Math.floor(Date.now()/1000)-row.generation_started)
  const duration=row.generation_started ? '已用 '+Math.floor(elapsed/60)+' 分 '+elapsed%60+' 秒' : '等待前序任务'
  let reference=''
  if(typicalSeconds){
   const estimate=s=>s<60?s+' 秒':Math.floor(s/60)+' 分 '+s%60+' 秒'
   if(!row.generation_started) reference=' · 开始后参考约 '+estimate(typicalSeconds)
   else if(elapsed>=typicalSeconds) reference=' · 已超过历史参考用时，仍在处理'
   else reference=' · 按历史用时估算，还需约 '+estimate(typicalSeconds-elapsed)
  }
  return '<div class="resume-progress" role="status"><strong>生成进度 '+percent+'%</strong><span>'+stage+'</span><progress aria-label="简历生成进度" max="100" value="'+percent+'"></progress><small>'+duration+reference+'</small></div>'
 }
 if(row.status==='可预览' && row.note) return '<p>'+html(row.note)+'</p>'
 if(cliFailed(row) && row.note.includes('请在 Codex 桌面环境中启动工作台')){
  return '<p role="status">上次生成未找到 Codex CLI。点击「重试生成简历」可单独重试此岗位。　'+time+'</p>'
 }
 if(row.status==='可预览' && row.generation_seconds) return '<p>生成完成 100%　·　用时 '+Math.floor(row.generation_seconds/60)+' 分 '+row.generation_seconds%60+' 秒</p>'
 if(row.status==='需处理' && row.note?.includes('Resume Matcher create_master_resume 失败') && row.note.includes('customSections')){
  return '<p role="status">底稿中的自定义栏目格式未通过 Resume Matcher 校验，本次未生成 PDF。</p>'
 }
 return '<p>'+html(row.note)+(row.note&&time?'　':'')+time+'</p>'
}
function revisionButtons(row){
 if(!row.selected || !row.version || row.status!=='可预览' || row.resume_engine!=='Resume Matcher') return ''
 const code=html(row.code)
 return (row.template_id==='uploaded-pdf'?'':'<button data-edit="'+code+'">在线修改正文</button>')+
        '<button data-upload="'+code+'">上传终稿 PDF</button>'+
        (ready(row)?'<button data-send="'+code+'">投递此岗</button>':'')
}
function revisionPath(row){return 'revision/'+row.code+'/'+row.version}
let editingRow
async function showRevision(row){
 const data=await api(revisionPath(row))
 editingRow=row
 $('editTarget').textContent=row.company+' · '+row.title
 $('editFields').innerHTML=data.fields.map(f=>'<label>'+html(f.label)+'<textarea rows="3">'+html(f.text)+'</textarea></label>').join('')
 $('editResume').showModal()
}
async function saveRevision(row,body){
 const result=await api(revisionPath(row),body)
 await loadQueue()
 const current=queue.find(r=>r.code===row.code && r.version===result.version)
 if(current){
  if($('editResume').open) $('editResume').close()
  document.querySelector('[data-pdf="/api/file/'+row.code+'/'+result.version+'/pdf"]')?.click()
  notice('已保存为本岗位的投递版本，请核对预览。')
 }
}
$('saveRevision').onclick=async e=>{
 const button=e.currentTarget
 button.disabled=true
 try{await saveRevision(editingRow,{fields:[...$('editFields').querySelectorAll('textarea')].map(el=>el.value)})}
 finally{button.disabled=false}
}
function uploadRevision(row){
 const input=document.createElement('input')
 input.type='file'
 input.accept='application/pdf,.pdf'
 input.onchange=async()=>{
  if(!input.files.length)return
  const body=new FormData()
  body.append('pdf',input.files[0])
  notice('正在检查终稿并生成预览…')
  await saveRevision(row,body)
 }
 input.click()
}
function queueCard(r){
 const base='/api/file/'+r.code+'/'+r.version
 return '<div class="queueitem"><span class="status">'+html(r.status)+'</span><h3>'+html(r.title)+'</h3><div>'+html(r.company)+'　<span class="muted">'+r.code+'</span></div>'+queueNote(r)+(r.channel?'<p>渠道　'+html(r.channel)+'　'+html(r.recipient)+'</p>':'')+(r.subject&&r.recipient?'<p>邮件主题　'+html(r.subject)+'</p>':'')+(r.receipt?'<p>回执　'+html(r.receipt)+'</p>':'')+'<div class="cardfoot">'+(r.version?'<button data-pages="'+r.pages+'" data-pdf="'+base+'/pdf">预览 PDF</button>'+(r.template_id==='uploaded-pdf'?'':'<a href="'+base+'/docx">Word 编辑副本</a>'): '')+revisionButtons(r)+(r.version&&r.template_id!=='uploaded-pdf'&&r.resume_engine==='Resume Matcher'&&!busy.includes(r.status)?'<button data-template-job="'+html(r.code)+'">更换 PDF 模板</button>':'')+external(r.target_url||r.url,r.status==='需处理'||r.channel==='原文办理'?'继续办理 ↗':'招聘原文 ↗')+(r.selected&&!busy.includes(r.status)?'<button data-remove="'+r.code+'">移除</button>':'')+'<button data-timeline="'+html(r.code)+'">时间轴</button>'+generateButton(r)+'</div></div>'
}
function renderQueue(){
 const records=queue.filter(r=>tracking.includes(r.status))
 const cards=queue.filter(pending).map(queueCard).join('')
 $('qrows').innerHTML=(cards||'<p class="empty">暂无待投递岗位，可在岗位广场勾选职位。</p>')+
   (records.length?'<h2 id="queueHistory">投递记录（'+records.length+'）</h2>'+records.map(queueCard).join(''):'')
 $('clearQueue').disabled=clearing||!queue.some(removable)
 $('generate').disabled=!queue.some(canGenerate)
 $('submit').disabled=!queue.some(ready)
}
let clearCodes=[],clearing=false
$('clearQueue').onclick=()=>{
 clearCodes=queue.filter(removable).map(r=>r.code)
 if(!clearCodes.length||clearing)return
 $('clearInfo').textContent='将从待投递列表移除 '+num(clearCodes.length)+' 个岗位。之后可以在岗位广场重新勾选。'
 $('clearDialog').showModal()
}
$('clearGo').onclick=async()=>{
 if(clearing||!clearCodes.length)return
 clearing=true
 $('clearQueue').disabled=true
 $('clearDialog').close()
 try{
  const {removed}=await api('queue/clear',{codes:clearCodes})
  notice('已移除 '+num(removed)+' 个岗位。'+(removed<clearCodes.length?'状态已变化的岗位已跳过。':''))
 }catch(error){notice(error.message)}
 finally{
  clearCodes=[]
  clearing=false
  await loadQueue()
 }
}
const ready=r=>r.selected&&r.version&&r.resume_engine==='Resume Matcher'&&!busy.includes(r.status)&&r.channel!=='原文办理'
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
$('qrows').onclick=e=>{
 const {edit,upload,send}=e.target.dataset
 if(e.target.dataset.timeline){showTimeline(e.target.dataset.timeline);return}
 if(edit||upload||send){
  const row=queue.find(r=>r.code===(edit||upload||send))
  if(!row)return
  if(edit)showRevision(row)
  else if(upload)uploadRevision(row)
  else if(ready(row))confirmRows([row])
  return
 }
 if(e.target.dataset.generateJob){
  const row=queue.find(item=>item.code===e.target.dataset.generateJob)
  if(row && (canGenerate(row)||canUpdate(row))){
   e.target.disabled=true
   generateResumes([row],canUpdate(row)).catch(error=>{notice(error.message);renderQueue()})
  }
  return
 }
 if(e.target.dataset.templateJob){templateJob=e.target.dataset.templateJob;openTab('templates');return}if(e.target.dataset.pdf){const doc=e.target.dataset.pdf;const pages=Number(e.target.dataset.pages);$('previewBody').innerHTML='<p>'+'<a href="'+html(doc)+'" target="_blank" rel="noopener">打开 PDF 原文件 ↗</a>'+'</p>'+Array.from({length:pages},(_,i)=>'<img alt="简历第 '+(i+1)+' 页" src="'+doc.replace(/pdf$/,'page-'+String(i+1).padStart(3,'0')+'.png')+'">').join('');$('preview').showModal()}if(e.target.dataset.remove)choose(e.target.dataset.remove,false)}
$('generate').onclick=()=>generateResumes(queue)
function confirmRows(rows){frozen=Object.fromEntries(rows.map(r=>[r.code,r.version]));$('confirmRows').innerHTML=rows.map(r=>'<p><b>'+html(r.company)+'　'+html(r.title)+'</b><br>'+html(r.channel)+'　'+html(r.recipient)+'　<a target="_blank" rel="noopener" href="/api/file/'+r.code+'/'+r.version+'/pdf">核对投递附件 PDF</a>　'+html(r.version.slice(0,8))+'</p>').join('');$('confirm').showModal()}
$('submit').onclick=()=>confirmRows(queue.filter(ready))
$('confirmGo').onclick=async()=>{$('confirm').close();const d=await api('batch/submit',{items:frozen});notice('已开始处理 '+d.queued+' 个岗位');await loadQueue()}
async function loadTemplates(){
 $('templateNote').textContent='正在读取样稿…'
 $('templateActions').hidden=true
 try{
   const [catalog]=await Promise.all([api('templates'),loadQueue()])
   templateCatalog=catalog
   if(!catalog.templates.some(t=>t.id===templateChoice))templateChoice=catalog.templates.find(t=>t.id===catalog.default_template)?.id||catalog.templates[0]?.id||''
   drawTemplates()
 }catch(error){
   $('templateGrid').replaceChildren()
   $('templateNote').textContent='读取模板失败。'+error.message
 }
}
function drawTemplates(){
 const catalog=templateCatalog
 const choice=catalog.templates.find(t=>t.id===templateChoice)
 const target=queue.find(r=>r.code===templateJob)
 $('templateGrid').replaceChildren()
 for(const t of catalog.templates){
   const card=document.createElement('article')
   card.className='template-card'
   card.classList.toggle('chosen-template',t.id===templateChoice)
   const label=document.createElement('label')
   const radio=document.createElement('input')
   radio.type='radio';radio.name='pdf-template';radio.value=t.id;radio.checked=t.id===templateChoice;radio.disabled=templateSaving
   radio.onchange=()=>{templateChoice=t.id;drawTemplates();document.querySelector('#templateGrid input:checked')?.focus()}
   const caption=document.createElement('span');caption.textContent=t.label
   const img=document.createElement('img');img.alt=t.label+'模板首页预览';img.loading='lazy';img.src=t.preview
   label.append(img,radio,caption)
   card.append(label)
   const footer=document.createElement('div');footer.className='template-foot'
   const current=document.createElement('small')
   current.textContent=[t.id===catalog.default_template?'默认模板':'',t.pages?t.pages+' 页':''].filter(Boolean).join(' · ')
   const pdf=document.createElement('a');pdf.href=t.pdf;pdf.target='_blank';pdf.rel='noopener';pdf.textContent='打开样稿 PDF ↗'
   footer.append(current,pdf);card.append(footer);$('templateGrid').append(card)
 }
 $('templateActions').hidden=!choice
 if(!choice){$('templateNote').textContent='暂无可选样稿。';return}
 $('templateChoice').textContent=choice.label
 $('templateTarget').textContent=target?target.company+' · '+target.title:''
 $('setDefault').disabled=templateSaving||choice.id===catalog.default_template
 $('setDefault').textContent=choice.id===catalog.default_template?'当前默认模板':'设为默认模板'
 $('applyTemplate').disabled=templateSaving||!target?.version||target.resume_engine!=='Resume Matcher'||busy.includes(target.status)
 $('applyTemplate').hidden=!target
 $('applyTemplate').textContent=templateSaving?'正在保存…':'用于这份岗位简历'
 $('templateNote').textContent='投递使用所选模板的 PDF。Word 文件供编辑正文。'
}
$('setDefault').onclick=async()=>{
 templateSaving=true;drawTemplates()
 try{await api('template/default',{template:templateChoice});templateCatalog.default_template=templateChoice;notice('已设为新生成简历的默认模板')}
 finally{templateSaving=false;drawTemplates()}
}
$('applyTemplate').onclick=async()=>{
 const row=queue.find(r=>r.code===templateJob)
 if(!row?.version||templateSaving)return
 templateSaving=true;drawTemplates()
 try{
   await api('template/apply',{code:row.code,version:row.version,template:templateChoice})
   await loadQueue()
   notice('PDF 模板已更新，可在待投递中预览。')
   openTab('queue')
 }finally{templateSaving=false;drawTemplates()}
}
let materialGroups = []
function libraryUrl(category, project) {
 return ['#profile', category, project].filter(Boolean).map((v,i)=>i ? encodeURIComponent(v) : v).join('/')
}
function librarySelection() {
 const parts=location.hash.split('/').slice(1).map(v=>decodeURIComponent(v))
 const group=materialGroups.find(g=>g.name===parts[0])
 return {group, project:group?.projects.find(p=>p.name===parts[1])}
}
function showLibrary() {
 const {group,project}=librarySelection()
 const trail=['<a href="#profile">全部分类</a>']
 if(group) trail.push('<a href="'+libraryUrl(group.name)+'">'+html(group.name)+'</a>')
 if(project) trail.push('<b>'+html(project.name)+'</b>')
 $('materialTrail').innerHTML=trail.join(' <span aria-hidden="true"> / </span> ')
 $('pickMaterial').textContent=project?'添加到此项目':group?'添加到此分类':'添加待归类材料'
 const list=$('files')
 if(!group) {
  list.className='category-grid'
  list.innerHTML=materialGroups.map(g=>'<a class="category-card" href="'+libraryUrl(g.name)+'"><i class="folder-icon" aria-hidden="true"></i><strong>'+html(g.name)+'</strong><small>'+num(g.projects.length)+' 个条目 · '+num(g.count)+' 份材料</small></a>').join('')
  return
 }
 list.className='material-list'
 if(!project) {
  list.innerHTML=group.projects.map(p=>'<a class="project-row" href="'+libraryUrl(group.name,p.name)+'"><strong>'+html(p.name)+'</strong><small>'+html(p.note)+'</small><span>'+num(p.files.length+p.references.length)+' 份材料 ›</span></a>').join('')
  return
 }
 function fileLink(f,label) {
  const directory=(f.path||'').split('/').slice(0,-1).join('/').replace('个人材料/原始资料/'+group.name+'/'+project.name,'').replace(/^\//,'')
  return '<a class="file-row" href="/api/materials/file/'+encodeURIComponent(f.id)+'" download><strong>'+html(f.name)+'</strong><small>'+html(directory)+'</small><span>'+html(label)+'</span></a>'
 }
 list.innerHTML='<p class="muted">'+html(project.note)+'</p>'+project.files.map(f=>fileLink(f,num(Math.ceil(f.size/1024))+' KB · 下载')).join('')+project.references.map(f=>fileLink(f,'来源简历 · 下载')).join('')
}
async function loadProfile() {
 const data=await api('materials')
 materialGroups=data.groups
 showLibrary()
 $('mailStatus').textContent=data.sender?'已配置 '+data.sender:'配置本人邮箱后，可向原文明示的招聘邮箱投递。'
}
$('pickMaterial').onclick=()=>$('upload').click()
$('upload').onchange=async e=>{
 const {group,project}=librarySelection()
 try {
  for(const f of e.target.files) {
   const body=new FormData()
   body.set('file',f)
   if(group) body.set('category',group.name)
   if(project) body.set('project',project.name)
   await api('materials',body)
  }
  notice('材料已保存')
 } finally {e.target.value='';await loadProfile()}
}
$('mail').onsubmit=async e=>{e.preventDefault();await api('mail',Object.fromEntries(new FormData(e.target)));e.target.elements.password.value='';await loadProfile();notice('发件设置已保存')}
let ruleRows=[]
function renderReminders(rows){
 $('reminderRows').innerHTML=rows.length?rows.map(r=>'<div class="reminder"><strong>'+html(r.title)+'</strong><small>'+html(String(r.due_at).slice(0,10))+'　'+(r.payload.level===0?'截止当天':'提前 '+num(r.payload.level)+' 天')+'</small><div><a href="/api/reminder/'+encodeURIComponent(r.dedupe_key)+'.ics">加入日历 (.ics)</a>　<button data-dismiss="'+html(r.dedupe_key)+'">忽略</button></div></div>').join(''):'<p class="empty">暂无截止日提醒。</p>'
 $('reminderCount').textContent=rows.length
}
async function loadRules(){
 const [p,policies,rem]=await Promise.all([api('profile'),api('policies'),api('reminders')])
 const form=$('profileForm')
 for(const key of ['graduation_start','graduation_end','degree','available_at','utc_offset']) form.elements[key].value=p[key]||''
 ruleRows=policies.rows
 $('policyRows').innerHTML=ruleRows.length?ruleRows.map((r,i)=>'<button class="rulecard" data-policy="'+i+'"><strong>'+html(r.company)+' · '+html(r.season)+'</strong><small>'+html(r.window_start||'未设窗口')+'～'+html(r.window_end||'未设窗口')+'　'+(r.confirmed?'已核实':'待核实')+(r.max_attempts?'　上限 '+num(r.max_attempts)+' 次':'')+(r.cooldown_days?'　冷却 '+num(r.cooldown_days)+' 天':'')+'</small></button>').join(''):'<p class="muted">尚未录入公司规则。可粘贴岗位编号，从招聘原文提取候选规则。</p>'
 $('attemptRows').innerHTML=policies.attempts.length?policies.attempts.map(a=>'<div class="reminder"><strong>'+html(a.company)+'</strong><small>'+num(a.count)+' 次　最近 '+html(String(a.last).slice(0,10))+(a.season?'　'+html(a.season):'')+'</small></div>').join(''):'<p class="muted">暂无本机投递记录。</p>'
 renderReminders(rem.rows)
}
$('profileForm').onsubmit=async e=>{
 e.preventDefault()
 await api('profile',Object.fromEntries(new FormData(e.target)))
 notice('毕业档案已保存');await loadRules();await search()
}
$('policyForm').onsubmit=async e=>{
 e.preventDefault()
 await api('policy',Object.fromEntries(new FormData(e.target)))
 notice('规则已保存；只有勾选「已人工核实」才会给出毕业资格结论');await loadRules();await search()
}
$('policyRows').onclick=e=>{
 const index=e.target.dataset.policy
 if(index===undefined)return
 const r=ruleRows[Number(index)], form=$('policyForm')
 for(const key of ['company','season','window_start','window_end','max_attempts','cooldown_days','evidence','source_url']) form.elements[key].value=r[key]||''
 form.elements.confirmed.checked=Boolean(r.confirmed)
}
$('suggestPolicy').onclick=async()=>{
 const code=$('suggestCode').value.trim().toUpperCase()
 if(!code)return notice('请输入岗位编号')
 try{
  const {suggestion}=await api('policy/suggest/'+encodeURIComponent(code))
  if(!suggestion)return notice('岗位原文里没有识别到毕业时间窗口，请人工录入')
  const form=$('policyForm')
  if(current?.code===code)form.elements.company.value=current.company
  for(const key of ['season','window_start','window_end','evidence'])form.elements[key].value=suggestion[key]||''
  form.elements.source_url.value=current?.code===code?current.url:''
  form.elements.confirmed.checked=false
  notice('已提取候选规则，请核对原文后勾选「已人工核实」')
 }catch(error){notice(error.message)}
}
$('reminderRows').onclick=async e=>{
 const key=e.target.dataset.dismiss
 if(!key)return
 await api('reminder/dismiss',{key});await loadRules()
}
async function loadReminderCount(){
 try{const d=await api('reminders');$('reminderCount').textContent=d.rows.length}catch(error){console.error(error)}
}
$('reminderBell').onclick=()=>openTab('rules')
async function loadProgress(){
 const data=await api('progress')
 $('progressRows').innerHTML=data.rows.length?data.rows.map(r=>{
  const options=(r.can_advance||[]).map(s=>'<option>'+html(s)+'</option>').join('')
  return '<div class="reminder"><strong>'+html(r.title||r.code)+'　'+html(r.status)+'</strong><small>'+html(r.company||'')+'　'+html(r.code)+
   '　距上次更新 '+num(r.stale_days)+' 天　待确认 '+num(r.pending)+' 条'+(r.next_check_at?'　下次回查 '+html(String(r.next_check_at).slice(11,16)+' UTC'):'')+'</small>'+
   (options?'<div><select data-progress-status="'+html(r.code)+'">'+options+'</select>　<button data-progress-manual="'+html(r.code)+'">人工登记进展</button>　<button data-progress-check="'+html(r.code)+'">立即回查官网</button></div>':'')+'</div>'
 }).join(''):'<p class="muted">暂无跟踪中的岗位。</p>'
 $('progressCandidates').innerHTML=data.candidates.length?data.candidates.map(e=>{
  const p=e.payload
  return '<div class="candidate"><strong>'+html(e.summary)+'</strong><small>'+html(p.code||'')+'　置信度 '+Math.round(Number(e.confidence)*100)+'%　'+html(String(p.observed_at||'').slice(0,10))+'</small>'+
   '<p class="quote">'+html(p.quote||'')+'</p><div><button data-progress-confirm="'+e.id+'" data-status="'+html(p.inferred_status||'')+'">确认进展</button>　<button data-progress-reject="'+e.id+'">忽略</button></div></div>'
 }).join(''):'<p class="muted">暂无待确认的官网线索。</p>'
}
$('refreshProgress').onclick=async()=>{await loadProgress();notice('进展已重新读取')}
$('progressRows').onclick=async e=>{
 const code=e.target.dataset.progressManual||e.target.dataset.progressCheck
 if(!code)return
 try{
  if(e.target.dataset.progressCheck){
   const d=await api('progress/check',{code})
   notice(d.status==='ok'?'回查完成，新增 '+d.added+' 条候选线索':d.reason||d.status)
  }else{
   const select=document.querySelector('[data-progress-status="'+code+'"]')
   await api('progress/manual',{code,status:select?.value})
   notice('进展已登记，变更已写入时间轴')
  }
 }catch(error){notice(error.message)}
 await loadProgress()
}
$('progressCandidates').onclick=async e=>{
 const id=e.target.dataset.progressConfirm||e.target.dataset.progressReject
 if(!id)return
 try{
  if(e.target.dataset.progressConfirm){
   await api('progress/confirm',{id:Number(id),status:e.target.dataset.status})
   notice('已确认进展并更新状态')
  }else{await api('progress/reject',{id:Number(id)});notice('已忽略线索')}
 }catch(error){notice(error.message)}
 await loadProgress()
}
function renderCandidates(rows){
 $('candidateRows').innerHTML=rows.length?rows.map(e=>{
  const p=e.payload, id=e.id
  return '<div class="candidate"><strong>'+html(p.kind||'线索')+' · '+html(p.subject||'')+'</strong>'+
   '<small>'+html(p.sender||'')+'　置信度 '+Math.round(Number(e.confidence)*100)+'%　关联 '+(p.code?html(p.code)+'（'+html(p.link_basis||'')+'）':'待人工指定')+'</small>'+
   '<p class="quote">'+html(p.quote||'')+'</p>'+
   '<label>岗位编号<input data-candidate-code="'+id+'" value="'+html(p.code||'')+'" placeholder="可留空"></label>'+
   '<label>原文时间<input data-candidate-when="'+id+'" value="'+html(p.when_text||'')+'" placeholder="如 2027-01-05 14:00"></label>'+
   '<div><button data-confirm="'+id+'">确认并加入日历</button>　<button data-reject="'+id+'">忽略</button></div></div>'
 }).join(''):'<p class="muted">暂无待确认线索。连接收件箱并同步后，这里会列出候选事件。</p>'
}
function renderCalendar(rows){
 $('calendarRows').innerHTML=rows.length?rows.map(e=>'<div class="reminder"><strong>'+html(e.payload.kind||'事件')+' · '+html(e.payload.code||e.payload.subject||'')+'</strong><small>'+html(e.payload.start_at||'未提供可解析时间')+'　原文 '+html(e.payload.when_matched||e.payload.when_text||'未标明')+'</small><div>'+(e.payload.start_at?'<a href="/api/calendar/event/'+e.id+'/ics">下载 .ics</a>':'<span class="muted">缺少时间，未生成日历项</span>')+'</div></div>').join(''):'<p class="muted">暂无已确认的日历项。</p>'
}
async function loadMailflow(){
 const [cfg,cand,cal]=await Promise.all([api('mail/config'),api('candidates'),api('calendar')])
 $('mailboxStatus').textContent=cfg.configured?'已连接 '+cfg.host+' / '+cfg.user+'（授权码仅在内存）':'未连接只读收件箱'
 const form=$('mailboxForm')
 for(const key of ['host','port','user','folder'])form.elements[key].value=cfg[key]||''
 form.elements.password.value=''
 renderCandidates(cand.rows);renderCalendar(cal.rows)
}
$('mailboxForm').onsubmit=async e=>{
 e.preventDefault()
 await api('mail/config',Object.fromEntries(new FormData(e.target)))
 e.target.elements.password.value=''
 notice('收件箱连接已保存在内存中');await loadMailflow()
}
$('clearMailbox').onclick=async()=>{await api('mail/config',{});notice('已清除连接');await loadMailflow()}
$('syncMailbox').onclick=async()=>{
 try{const d=await api('mail/sync',{});notice(d.status==='not-configured'?'请先保存收件箱连接':'同步完成，新增 '+d.added+' 条候选线索');await loadMailflow()}
 catch(error){notice(error.message)}
}
$('candidateRows').onclick=async e=>{
 const id=e.target.dataset.confirm||e.target.dataset.reject
 if(!id)return
 const field=name=>document.querySelector('[data-candidate-'+name+'="'+id+'"]')?.value||''
 try{
  if(e.target.dataset.confirm){
   await api('mail/confirm',{id:Number(id),code:field('code').trim(),when_text:field('when')})
   notice('已确认并加入日历')
  }else{await api('mail/reject',{id:Number(id)});notice('已忽略该线索')}
 }catch(error){notice(error.message)}
 await loadMailflow()
}
meta=await api('meta')
$('summary').textContent='中国大陆 '+num(meta.groups.CN||0)+' 个岗位　 /　中国香港 '+num(meta.groups.HK||0)+' 个岗位'
$('stamp').textContent='最近观测 '+(meta.stamp||'未知')
if(meta.refresh_status?.length) $('stamp').title=meta.refresh_status.join('\n')
await loadQueue();await search(Number(filters.get('page'))||1)
if(location.hash) await switchTab(location.hash.slice(1))
setInterval(()=>{if(tab==='queue'&&!document.hidden)loadQueue()},3500)
await loadReminderCount()
setInterval(()=>{if(!document.hidden){loadReminderCount();if(tab==='mailflow')loadMailflow();if(tab==='progress')loadProgress()}},60000)

