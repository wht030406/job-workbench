import { api } from './api.js';
import { $, html, notice, num } from './dom.js';

export async function loadProgress(){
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
