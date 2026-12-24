import { api } from './api.js';
import { $, html, notice } from './dom.js';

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
export async function loadMailflow(){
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
