/* Manga UI uses the existing text-only DOM helpers and HTTP(S) link validation. */
window.MangaUI=(()=>{
  const names={zh:'简体中文','zh-hk':'繁体中文',ja:'日文',ko:'韩文',en:'英文',fr:'法文',es:'西班牙文','es-la':'拉美西语',ru:'俄文','pt-br':'巴西葡语',de:'德文',it:'意大利文',id:'印尼文',vi:'越南文',th:'泰文',unknown:'语言未知'};
  const status={ongoing:'连载中',completed:'已完结',hiatus:'暂停',cancelled:'已取消',unknown:'状态未知'};
  Object.assign(names,{ar:'阿拉伯文',uk:'乌克兰文',tr:'土耳其文',pl:'波兰文',hu:'匈牙利文',he:'希伯来文',ca:'加泰罗尼亚文',cs:'捷克文',sr:'塞尔维亚文',la:'拉丁文',mn:'蒙古文',pt:'葡萄牙文'});
  const $m=s=>document.querySelector(s);
  function readingEntry(version,row={}){
    const v={...version};let host='';try{host=new URL(v.url||row.url).hostname.toLowerCase();}catch{}
    if(!['reading_directory','official','reference'].includes(v.entry_role))v.entry_role=['mangadex.org','www.mangadex.org'].includes(host)?'reading_directory':['mangaupdates.com','www.mangaupdates.com'].includes(host)?'reference':['MangaDex external link','MangaDex official link'].includes(row.provider)?'official':'unknown';
    if(!['free','free_partial','paid','claimed_free'].includes(v.cost)||!String(v.cost_evidence||'').trim()){
      v.cost='unknown';const title=row.title||'';
      if(/免费(?:在线|下拉式){0,2}(?:阅读|看|章节|试读)|\bread\s+(?:online\s+)?(?:for\s+)?free\b|\bfree\s+(?:online\s+)?(?:reading|chapters|manga)\b/i.test(title)&&!/(?:不|非|无)(?:支持|提供)?免费|\b(?:not|no|non)(?:[\s-]+(?:longer|available))?[\s-]+free\b/i.test(title))v.cost='claimed_free';
    }
    if(v.entry_check&&(['mismatch','login_required','unavailable'].includes(v.entry_check.state)||['mismatch','login_required','unavailable'].includes(v.entry_check.chapter_state)))v.cost='unknown';
    return v;
  }
  function readingPriority(v){
    if(v.cost==='free')return 0;if(v.cost==='free_partial')return 1;if(v.cost==='claimed_free')return 2;if(v.cost==='paid')return 6;
    return v.entry_role==='reading_directory'?3:['official','reference'].includes(v.entry_role)?5:4;
  }
  let sortTask=null;
  function options(){return {mode:$m('#manga-mode').value,languages:[...document.querySelectorAll('[name=manga-language]:checked')].map(x=>x.value),include_tags:$m('#manga-include').value.split(/[,，]/).map(x=>x.trim()).filter(Boolean),exclude_tags:$m('#manga-exclude').value.split(/[,，]/).map(x=>x.trim()).filter(Boolean),status:$m('#manga-status').value,length:$m('#manga-length').value,min_chapters:Number($m('#manga-min').value),sort:$m('#manga-sort').value};}
  function changeKind(){
    const comic=$m('[name=kind]:checked').value==='manga';$m('#manga-options').hidden=!comic;
    const topic=$m('#manga-mode').value==='topic';
    $m('#query').placeholder=comic?(topic?'输入题材，例如：百合、奇幻、校园…':'输入漫画名称、原名或作品网址…'):'输入书名、课程名称或学习主题…';
    $m('#query').setAttribute('aria-label',comic?(topic?'漫画题材或标签':'漫画名称或作品网址'):'书名或学习主题');
    $m('#manga-help').textContent=topic?'查找跨语言的标签列表、推荐清单与漫画作品。标签组合按包含条件匹配，未知信息保留并提示。':'输入中文译名、原名或作品网址，尝试识别其他语言版本。网站语言不等于阅读语言。';
  }
  function restore(task){
    if(task.kind==='manga'){
      const o=task.manga||{};
      $m('#manga-mode').value=o.mode||'work';$m('#manga-sort').value=o.sort||'progress';
      for(const el of document.querySelectorAll('[name=manga-language]'))el.checked=(o.languages||['all']).includes(el.value);
      $m('#manga-include').value=(o.include_tags||[]).join('，');$m('#manga-exclude').value=(o.exclude_tags||[]).join('，');
      $m('#manga-status').value=o.status||'any';$m('#manga-length').value=o.length||'any';$m('#manga-min').value=o.min_chapters||0;
    }
    changeKind();
  }
  function copyButton(url){
    const b=node('button','复制网址','secondary');b.type='button';
    b.onclick=async()=>{
      const field=node('textarea',undefined,'copy-field');field.value=url;field.readOnly=true;field.setAttribute('aria-label','待复制漫画网址');b.parentElement.append(field);field.focus();field.select();
      let copied=false;
      if(navigator.clipboard?.writeText){let timer;try{await Promise.race([navigator.clipboard.writeText(url),new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('timeout')),1200);})]);copied=true;}catch{}finally{clearTimeout(timer);}}
      if(!copied){field.focus();field.select();try{copied=document.execCommand('copy');}catch{}}
      if(copied){field.remove();b.textContent='已复制';notice('已复制漫画页面网址。');setTimeout(()=>b.textContent='复制网址',1800);}else notice('自动复制失败，网址已选中，请按 Ctrl+C 复制。');
    };return b;
  }
  function workCard(work,task){
    const article=node('article',undefined,'manga-work result-card');article.append(node('h3',work.title,'manga-title'));
    const badges=node('div',undefined,'badges');badges.append(node('span',work.identity==='source'?'资料源作品匹配':'可能相关 · 同一作品待核实','badge '+(work.identity==='source'?'':'warning')),node('span',status[work.status]||work.status,'badge'),node('span','原作：'+(names[work.original_language]||work.original_language),'badge'));
    for(const tag of work.tags||[])badges.append(node('span',tag,'badge'));
    article.append(badges);
    if(work.authors?.length)article.append(node('p','作者：'+work.authors.join(' / '),'muted'));
    if(work.aliases?.length){const d=node('details',undefined,'manga-aliases');d.append(node('summary','作品别名 · '+work.aliases.length),node('p',work.aliases.join(' / ')));article.append(d);}
    if(work.original_last_chapter!=null)article.append(node('p','资料源标注原作最后话号：'+work.original_last_chapter+'；不代表任何站点完整可读。','muted'));
    if(work.filter_unknown)article.append(node('p','部分语言、话数或连载状态未知，暂时保留；不表示已满足全部筛选条件。','manga-warning'));
    const wrap=node('div',undefined,'manga-table-wrap'),table=node('table',undefined,'manga-versions'),head=node('thead'),tr=node('tr');
    for(const text of ['语言与来源','目录进度','访问与证据','网址'])tr.append(node('th',text));head.append(tr);table.append(head);const body=node('tbody');
    for(const v of work.versions||[]){
      const row=node('tr'),language=node('td');language.append(node('strong',names[v.language]||v.language),node('small',v.source||''));
      language.append(node('small',({reading_directory:'阅读 / 章节目录',official:'官网 / 原版来源',reference:'作品资料页',unknown:'候选页面'})[v.entry_role]||'候选页面'));
      const progress=node('td');progress.append(node('span',v.highest_chapter==null?'最高话号未知':'最高第 '+v.highest_chapter+' 话'));
      progress.append(node('small',v.chapter_count==null?'目录话数未知':v.chapter_count+' 个去重编号条目'));
      if(v.continuity==='gaps')progress.append(node('small','编号有缺口，可能缺话','manga-warning'));else progress.append(node('small','连续性未核实'));
      const access=node('td');access.append(node('span',v.read_status==='login_required'?'需要登录':v.read_status==='read'?'公开页面已读取':'可读性未核实'));
      access.append(node('small',({free:'免费阅读（有证据）',free_partial:'部分章节免费',claimed_free:'页面标称免费（待核实）',paid:'收费（有证据）',unknown:'是否免费待核实'})[v.cost]||'是否免费待核实'));
      const d=node('details');d.append(node('summary','查看依据'),node('p',v.evidence||'来源页面或资料链接；章节内容、付费情况尚未核实。'));
      if(v.cost_evidence)d.append(node('p','费用依据：'+v.cost_evidence));
      if(v.observed_at)d.append(node('small','检查时间：'+new Date(v.observed_at).toLocaleString('zh-CN')));
      const check=v.entry_check;
      if(check){
        const states={directory:'已发现目录',chapter_page:'已发现章节页',login_required:'需要登录',paywall:'章节需要付费',mismatch:'作品名不匹配',unavailable:'读取未完成',unverified:'尚未确认阅读入口'};
        access.append(node('small','入口检查：'+(states[check.state]||'尚未确认')));
        if(check.chapter_state)access.append(node('small','章节检查：'+(states[check.chapter_state]||'尚未确认')));
        access.append(node('small','图片未验证'));
        if(check.note)d.append(node('p',check.note));
        if(check.chapter_note)d.append(node('p','章节：'+check.chapter_note));
        if(check.checked_at)d.append(node('small','入口检查时间：'+new Date(check.checked_at).toLocaleString('zh-CN')));
      }
      access.append(d);const actions=node('td');actions.append(link('打开页面 ↗',v.url,'secondary'),copyButton(v.url));
      const inspect=node('button','检查入口','secondary');inspect.type='button';inspect.disabled=['running','queued'].includes(task.status);
      inspect.onclick=async()=>{inspect.disabled=true;inspect.textContent='正在检查…';try{await checkMangaEntry(v.row_id,v.url);}finally{inspect.disabled=false;inspect.textContent='检查入口';}};
      actions.append(inspect);
      if(check?.chapter_url)actions.append(link('打开章节 ↗',check.chapter_url,'secondary'));
      row.append(language,progress,access,actions);body.append(row);
    }
    table.append(body);wrap.append(table);article.append(wrap);return article;
  }
  function render(task,rows,filter){
    const sections=[];const info=node('section',undefined,'manga-summary');
    info.append(node('strong',task.manga?.mode==='topic'?'题材发现 · 分类页与漫画作品':'指定作品 · 跨语言版本'));
    info.append(node('p','免费入口优先，同档按所选方式排列；标称免费与阅读目录优先于官网和资料页，是否免费、能否阅读分别标注。话数仅比较已读取的目录信息。','muted'));
    if(task.discovered_aliases?.length)info.append(node('p','已识别别名：'+task.discovered_aliases.slice(0,6).join(' / '),'muted'));
    for(const source of task.manga_sources||[]){const state=({ready:'已返回',partial:'部分返回',skipped:'本模式未查询',unsupported:'此标签未适配',unavailable:'读取失败',error:'读取失败',cancelled:'已停止'})[source.status]||source.status;info.append(node('p',source.name+'：'+state+' · '+(source.note||''),'manga-source-state'));}
    sections.push(info);
    const listSection=(title,items)=>{if(!items.length)return;const s=node('section',undefined,'result-group');s.append(node('h3',title+' · '+items.length,'group-heading'));for(const item of items)s.append(resultCard(item));sections.push(s);};
    if(filter==='resource'||filter==='low'){listSection(filter==='resource'?'漫画文件与网盘入口':'低相关线索',rows);return sections;}
    listSection('标签 / 分类列表页',rows.filter(r=>r.match_level!=='low'&&r.manga?.page_type==='tag_list'));
    const byId=new Map(rows.filter(r=>r.match_level!=='low').map(r=>[r.id,r]));let works=(task.manga_works||[]).map(w=>({...w,versions:w.versions.filter(v=>byId.has(v.row_id)).map(v=>readingEntry(v,byId.get(v.row_id))).sort((a,b)=>readingPriority(a)-readingPriority(b)||(b.highest_chapter??-1)-(a.highest_chapter??-1))})).filter(w=>w.versions.length);
    const sort=$m('#manga-result-sort').value;
    const chapterKey=w=>Math.max(-1,...w.versions.map(v=>v.chapter_count??-1));
    const highKey=w=>Math.max(-1,...w.versions.map(v=>v.highest_chapter??-1));
    works.sort((a,b)=>{
      let extra=0;if(sort==='updated')extra=(b.updated_at||'').localeCompare(a.updated_at||'');if(sort==='completed')extra=Number(b.status==='completed')-Number(a.status==='completed');if(sort==='chinese')extra=Number(b.versions.some(v=>['zh','zh-hk'].includes(v.language)))-Number(a.versions.some(v=>['zh','zh-hk'].includes(v.language)));
      return Math.min(...a.versions.map(readingPriority))-Math.min(...b.versions.map(readingPriority))||Number(b.identity==='source')-Number(a.identity==='source')||extra||(sort==='relevance'?0:chapterKey(b)-chapterKey(a)||highKey(b)-highKey(a));
    });
    if(works.length){const s=node('section',undefined,'result-group');s.append(node('h3','漫画作品与版本 · '+works.length,'group-heading'));for(const w of works)s.append(workCard(w,task));sections.push(s);}
    const grouped=new Set(works.flatMap(w=>w.rows));
    listSection('推荐、讨论与其他入口',rows.filter(r=>r.match_level!=='low'&&!grouped.has(r.id)&&(['share','file'].includes(r.kind)||!['tag_list','work'].includes(r.manga?.page_type))));
    const low=rows.filter(r=>r.match_level==='low');
    if(low.length){const folded=node('details',undefined,'result-group');folded.append(node('summary','低可信候选 · '+low.length));for(const r of low)folded.append(resultCard(r));sections.push(folded);}
    if(!rows.length)info.append(node('p',['running','queued'].includes(task.status)?'正在查询公开资料与网页，结果会逐步出现。':'当前筛选没有候选。可展开路线，使用手动搜索入口或调整标签。'));
    return sections;
  }
  function onTask(task){
    $m('#manga-result-sort').hidden=task.kind!=='manga';
    if(sortTask!==task.id){sortTask=task.id;if(task.kind==='manga')$m('#manga-result-sort').value=task.manga?.sort||'progress';}
  }
  function init(){
    const select=node('select');select.id='manga-result-sort';select.hidden=true;select.setAttribute('aria-label','漫画结果排序');
    for(const option of $m('#manga-sort').options){const o=node('option',option.textContent);o.value=option.value;select.append(o);}
    $m('.results-toolbar').append(select);select.onchange=()=>{resultSignature='';renderResults();};
    document.querySelectorAll('[name=kind]').forEach(el=>el.addEventListener('change',changeKind));$m('#manga-mode').addEventListener('change',changeKind);
    document.querySelectorAll('[name=manga-language]').forEach(el=>el.addEventListener('change',()=>{
      if(el.checked&&el.value==='all')document.querySelectorAll('[name=manga-language]').forEach(x=>x.checked=x.value==='all');
      else if(el.checked)$m('[name=manga-language][value=all]').checked=false;
      if(!document.querySelector('[name=manga-language]:checked'))$m('[name=manga-language][value=all]').checked=true;
    }));changeKind();
  }
  return {init,options,changeKind,restore,render,onTask};
})();
