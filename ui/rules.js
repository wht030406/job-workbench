import { api } from './api.js';
import { $, html, notice, num } from './dom.js';
import { searchSavedPage } from './browse.js';

let ruleRows=[]
function renderReminders(rows){
 $('reminderRows').innerHTML=rows.length?rows.map(r=>'<div class="reminder"><strong>'+html(r.title)+'</strong><small>'+html(String(r.due_at).slice(0,10))+'　'+(r.payload.level===0?'截止当天':'提前 '+num(r.payload.level)+' 天')+'</small><div><a href="/api/reminder/'+encodeURIComponent(r.dedupe_key)+'.ics">加入日历 (.ics)</a>　<button data-dismiss="'+html(r.dedupe_key)+'">忽略</button></div></div>').join(''):'<p class="empty">暂无截止日提醒。</p>'
 $('reminderCount').textContent=rows.length
}
export async function loadRules(){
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
 notice('毕业档案已保存');await loadRules();await searchSavedPage()
}
$('policyForm').onsubmit=async e=>{
 e.preventDefault()
 await api('policy',Object.fromEntries(new FormData(e.target)))
 notice('规则已保存；只有勾选「已人工核实」才会给出毕业资格结论');await loadRules();await searchSavedPage()
}
$('policyRows').onclick=e=>{
 const index=e.target.closest('[data-policy]')?.dataset.policy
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
  const current=await api('job/'+encodeURIComponent(code))
  form.reset()
  form.elements.company.value=current.company||''
  for(const key of ['season','window_start','window_end','evidence'])form.elements[key].value=suggestion[key]||''
  form.elements.source_url.value=current.url||''
  form.elements.confirmed.checked=false
  notice('已提取候选规则，请核对原文后勾选「已人工核实」')
 }catch(error){notice(error.message)}
}
$('reminderRows').onclick=async e=>{
 const key=e.target.dataset.dismiss
 if(!key)return
 await api('reminder/dismiss',{key});await loadRules()
}
export async function loadReminderCount(){
 try{const d=await api('reminders');$('reminderCount').textContent=d.rows.length}catch(error){console.error(error)}
}
