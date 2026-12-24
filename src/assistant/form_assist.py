"""Read visible form controls and apply a single reviewed set of values."""
import re
import secrets

from src.assistant.form_matching import (
    BLOCKED, RULES, SCOPES, TITLES, classify, dates, field_value, key_for, norm,
    origin, plan, records,
)


# Only metadata from visible controls. Never read existing values into Python.
CONTROL = """e => {
 const visible = n => n.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}) &&
    n.getBoundingClientRect().width>1 && n.getBoundingClientRect().height>1;
 if(!visible(e)||e.matches(':disabled,[readonly],[aria-disabled=true]')||e.closest('[aria-hidden=true],[inert]'))return null;
 const type=e.tagName==='SELECT'?'select':e.type;
 if(e.multiple || !['text','email','tel','url','month','number','textarea','select','date','radio','checkbox','file'].includes(type))return null;
 const text=n=>(n?.innerText||'').trim();
 const byId=(e.getAttribute('aria-labelledby')||'').split(' ').map(k=>text(document.getElementById(k))).join(' ').trim();
 const box=e.closest('.form-item,.ant-form-item,.el-form-item,.form-group,[data-field]');
 const labelText=n=>{if(!n)return '';const c=n.cloneNode(true);
   c.querySelectorAll('select,textarea,input,button,script,style').forEach(el=>el.remove());return c.textContent.trim()};
 const label=e.getAttribute('aria-label')||byId||labelText(e.labels?.[0])||
    text(box?.querySelector('label,.label,.form-label'))||e.placeholder||e.name||'';
 const section=e.closest('fieldset,[role=group],section,.form-section,[data-section],.experience-item');
 const heading=section?.getAttribute('aria-label')||text(section?.querySelector('legend,h2,h3,h4,.section-title'))||
   section?.getAttribute('data-section')||'';
 const option=e.selectedOptions?.[0];
 const empty=type==='select'?(!option||(!e.value && (!option.text.trim()||/请选择|請選擇|select|choose|^[-–]+$/i.test(option.text)))):
      !e.value;
 const combined=label+' '+(e.name||'')+' '+(e.id||'')+' '+(e.autocomplete||'')+' '+(e.placeholder||'');
 return {type,label:label.slice(0,90),heading:heading.slice(0,70),hint:combined.slice(0,320),
   group:section?[...document.querySelectorAll('fieldset,[role=group],section,.form-section,[data-section],.experience-item')].indexOf(section):-1,
   required:e.required||e.getAttribute('aria-required')==='true'||label.includes('*'),
   options:type==='select'?[...e.options].filter(o=>!o.disabled&&o.value).map(o=>o.label.trim()):[],
   empty,limit:e.maxLength||-1,combo:e.getAttribute('role')==='combobox'||!!e.list,
   listId:e.getAttribute('aria-controls')||e.getAttribute('aria-owns')||e.getAttribute('list')||'',
   url:location.href,form:e.form?.action||location.href};
}"""


class Review:
    """Bind a single-use approval to the exact controls and a single page."""
    def __init__(self,page,resume,ask=None):
        self.page=page
        self.url=page.url
        self.token=secrets.token_hex(16)
        self.controls=[]
        self.metas=[]
        for el in page.query_selector_all("input,select,textarea")[:250]:
            meta=el.evaluate(CONTROL)
            if meta:
                self.controls.append(el)
                self.metas.append(meta)
        self.warning=plan(self.metas,resume,ask)

    def preview(self):
        keys=("label","heading","required","value","source","skip","ai","choices")
        return dict(token=self.token,warning=self.warning,
                    rows=[{k:m[k] for k in keys} for m in self.metas])

    def choose_option(self,el,value):
        """Resolve only the associated popup, or one unambiguous visible listbox."""
        el.click(timeout=1500)
        if self.page.url!=self.url or el.input_value():
            return
        list_id=el.get_attribute("aria-controls") or el.get_attribute("aria-owns")
        if list_id:
            if not re.fullmatch(r"[\w:.-]+",list_id):
                return
            popup=self.page.locator(f'[id="{list_id}"]')
        else:
            popup=self.page.locator('[role="listbox"]:visible')
        option=popup.get_by_role("option",name=value,exact=True)
        option.wait_for(state="visible",timeout=1500)
        if (popup.count()==1 and self.page.url==self.url and not el.input_value()
                and option.evaluate("""e=>!e.closest('a,button,input,[aria-disabled=true],[role=button]')""")):
            option.click(timeout=1500)

    def fill(self,token,indices,choices=None):
        if not self.token or token!=self.token or self.page.url!=self.url:
            raise ValueError("页面已变化，请重新识别。")
        if not isinstance(indices,list) or not indices or any(
                type(i)!=int or not 0<=i<len(self.metas) for i in indices):
            raise ValueError("请勾选可填写的字段。")
        if choices is not None and not isinstance(choices,dict):
            raise ValueError("字段选择无效。")
        approved={}
        for i in indices:
            meta=self.metas[i]
            selected=(choices or {}).get(str(i),meta["source"])
            approved[i]=next((c["value"] for c in meta["choices"] if c["source"]==selected),None)
            if not approved[i]:
                raise ValueError("字段或经历已变化，请重新识别。")
        self.token=None
        done=0
        for i in sorted(set(indices)):
            m,el=self.metas[i],self.controls[i]
            try:
                fresh=el.evaluate(CONTROL)
                if (not fresh or self.page.url!=self.url or not fresh["empty"] or
                        any(fresh[k]!=m[k] for k in fresh)):
                    continue
                value=approved[i]
                if m["type"]=="select":
                    el.select_option(label=value,timeout=2000)
                    actual=el.evaluate("e=>e.selectedOptions[0]?.label.trim()")
                elif m["combo"]:
                    self.choose_option(el,value)
                    actual=el.input_value()
                else:
                    el.fill(value,timeout=2000)
                    el.evaluate("e=>e.blur()")
                    actual=el.input_value()
                if actual==value and el.evaluate("e=>e.validity.valid"):
                    done+=1
            except Exception:
                # Dynamic controls may be replaced after a dependent selection.
                continue
        return dict(filled=done,skipped=len(set(indices))-done)
