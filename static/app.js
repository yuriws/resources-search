const $ = (s) => document.querySelector(s);
const labels = {web:'网页搜索',forum:'论坛发现',telegram:'Telegram',tieba:'贴吧',drive:'网盘链接',aggregate:'聚合平台'};
const platforms = {weibo:'微博',x:'X / Twitter',bilibili:'B站',zhihu:'知乎',xiaohongshu:'小红书',douban:'豆瓣'};
const states = {queued:'等待执行',running:'正在查找',found:'发现线索',no_match:'本轮无匹配',partial:'部分完成',unavailable:'自动查询不可用',error:'执行失败',cancelled:'已停止',completed:'本轮已完成',interrupted:'上次已中断',login_required:'需要登录'};
const validation = {unchecked:'链接未检测',ok:'链接有效',bad:'链接已失效',locked:'需要提取码',unsupported:'暂不支持检测',uncertain:'检测不确定'};
states.skipped='未查询（预算不足）';
states.bridge_unavailable='浏览器桥接未连接';states.network_unavailable='网络不可达';states.checking='正在检查连接';states.ready='已连接';
const serviceStates={ready:'可连接',installed:'已安装',public:'公开来源',unavailable:'未连接',error:'异常',bridge_unavailable:'桥接未连接',network_unavailable:'网络不可达'};
let current = null, filter = 'all', pollTimer = null, selectedId = null;
let viewVersion = 0, taskRequest = null, resultSignature = '';
const cardCache = new Map(), groupCache = new Map();

function node(tag, text, cls) { const n=document.createElement(tag); if(text!==undefined)n.textContent=text; if(cls)n.className=cls; return n; }
function link(text,url,cls) { const a=node('a',text,cls); try {const u=new URL(url); if(!['http:','https:'].includes(u.protocol))return node('span',text); a.href=u.href;}catch{return node('span',text);} a.target='_blank';a.rel='noopener noreferrer';return a; }
function notice(message='') { $('#notice').textContent=message;$('#notice').hidden=!message; }
async function api(path,body,options={}) {const r=await fetch(path,{...options,...(body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-Resource-Finder':'1'},body:JSON.stringify(body)})});const data=await r.json();if(!r.ok)throw Error(data.error||'服务请求失败');return data;}
async function checkMangaEntry(rowId,url){
  const id=current.id,version=viewVersion;
  try{const task=await api(`/api/tasks/${id}/check-manga`,{row_id:rowId,url});if(version!==viewVersion||selectedId!==id||(task.manga_check_revision||0)<(current.manga_check_revision||0))return;renderTask(task);notice('入口检查已更新。图片内容未验证，可打开原页面继续查看。');}
  catch(error){if(version===viewVersion&&selectedId===id)notice(error.message);}
}
function formatTime(value) {return new Date(value).toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',second:'2-digit'});}
function manualSearchUrl(engine,query) {
  const url=new URL(engine==='baidu'?'https://www.baidu.com/s':'https://www.bing.com/search');
  url.searchParams.set(engine==='baidu'?'wd':'q',query);
  return url.href;
}
function manualRouteEntries(key,route,task) {
  if(!task?.query)return null;
  const section=node('section',undefined,'manual-entries');
  section.setAttribute('aria-label',labels[key]+'手动入口');
  section.append(node('strong','手动继续查找'),node('p','搜索入口按本次主题生成，尚未验证有资源。你可以自行打开、登录并继续查找。','muted'));
  const hints={web:'',forum:'论坛 资源',telegram:'site:t.me',tieba:'site:tieba.baidu.com/p/',drive:'网盘 资源',aggregate:'资源搜索 聚合'};
  const fallback=[task.query,task.author,hints[key]].filter(Boolean).join(' ');
  const queries=route.channels?Object.values(route.channels).map(channel=>({label:channel.label,query:channel.queries?.[0]})):
    (route.queries?.length?route.queries:[fallback]).slice(0,2).map(query=>({query}));
  const list=node('ul',undefined,'manual-search-list');const seen=new Set();
  for(const item of queries){
    if(!item.query||seen.has(item.query))continue;seen.add(item.query);
    const li=node('li');li.append(node('p',(item.label?item.label+'：':'')+item.query));
    const actions=node('div',undefined,'manual-search-actions');
    actions.append(link('百度搜索 ↗',manualSearchUrl('baidu',item.query),'secondary'),link('必应搜索 ↗',manualSearchUrl('bing',item.query),'secondary'));
    li.append(actions);list.append(li);
  }
  section.append(list);
  const failedReads=new Set(['login_required','blocked','unavailable','error']);
  const sources=(task.candidates||[]).filter(row=>(row.routes||[row.route]).includes(key)&&row.kind==='clue');
  sources.sort((a,b)=>Number(failedReads.has(b.read_status))-Number(failedReads.has(a.read_status)));
  if(sources.length){
    section.append(node('p','已发现的页面（包括未读取或需要登录的页面）：'));
    const pages=node('ul',undefined,'manual-source-list');
    for(const row of sources.slice(0,5)){
      const li=node('li');li.append(link(row.title||row.url,row.url),node('span',row.url,'manual-source-url'));pages.append(li);
    }
    section.append(pages);
    if(sources.length>5)section.append(node('p','更多页面可在下方“来源线索”中按本路线筛选查看。','muted'));
  }else{
    section.append(node('p','本路线尚未发现具体来源网址；以上链接用于手动搜索。','muted'));
  }
  return section;
}
function routeTitle(route, disk, shares) {
  const cache=route.pansou;
  if(['queued','cancelled','interrupted','error'].includes(route.status))return states[route.status];
  if(route.status==='running'){
    if(cache?.state==='retrying')return '超时重试中';
    if(cache?.polling)return '等待上游 · 后台收集';
    return '正在查找';
  }
  if(cache?.state==='error')return /超时|timeout|timed out/i.test(cache.error||cache.error_code)?'PanSou 请求超时':'PanSou 不可用';
  if(disk){
    if(route.status==='unavailable')return '服务不可用';
    if(route.fallback_note)return /超时|timeout/i.test(route.fallback_note)?'网页补搜超时':'网页补搜未完成';
    if(route.status==='partial'&&!['budget_exhausted','poll_limit'].includes(cache?.state))return '查询未完成';
    return shares?'本轮完成':'未找到网盘链接';
  }
  return states[route.status]||route.status;
}
async function retryRoute(key,button){
  const id=current.id,version=viewVersion;
  button.disabled=true;
  try{
    await api(`/api/tasks/${id}/retry`,{route:key,mode:$('#search-mode').value});
    if(version!==viewVersion||selectedId!==id)return;
    notice();await selectTask(id);
  }catch(error){if(version===viewVersion)notice(error.message);button.disabled=false;}
}
function renderRoutes(routes={}) {
  for(const [i,[key,label]] of Object.entries(labels).entries()) {
    const route=routes[key]||{status:'queued',count:0};
    let card=$(`#routes [data-route="${key}"]`);
    if(!card){card=node('details');card.dataset.route=key;$('#routes').append(card);}
    card.className='route-card '+route.status;
    const summary=node('summary');const top=node('div',undefined,'route-top');
    top.append(node('span','0'+(i+1),'route-number'),node('span',label));
    const rows=(current?.candidates||[]).filter(r=>(r.routes||[r.route]).includes(key));
    const countKind=kind=>rows.filter(r=>r.kind===kind).length;
    const shares=countKind('share'),disk=['drive','aggregate'].includes(key);
    const status=node('div',undefined,'route-status');
    status.append(node('span',routeTitle(route,disk,shares)),node('b',route.count?route.count+' 候选':''));summary.append(top,status);
    if(routes[key])summary.append(node('div',`网盘 ${shares} · 文件 ${countKind('file')} · 线索 ${countKind('clue')}`,'route-coverage'));
    if(route.pansou?.retries)summary.append(node('div',`已自动重试 ${route.pansou.retries} 次`,'route-coverage'));
    if(route.channels){const social=Object.entries(route.channels).filter(([key])=>key!=='general');summary.append(node('div',`社交平台索引 ${social.filter(([,c])=>c.executed_queries?.length).length} / ${social.length} 已尝试`,'route-coverage'));}
    if(route.native)summary.append(node('div','原生入口：'+(states[route.native.status]||route.native.status),'route-coverage'));
    const body=node('div',undefined,'route-detail');body.append(node('p',route.scope||'等待执行'));
    if(route.native)body.append(node('p',route.native.note,'route-error'));
    if(route.note)body.append(node('p',route.note,'route-error'));
    if(route.pansou){
      const cache=route.pansou;
      const stage=cache.polling?'后台收集中':cache.state==='error'?'读取失败':cache.state==='cancelled'?'已停止':cache.state==='budget_exhausted'?'已到采集时限':'本轮采集结束';
      body.append(node('p',`PanSou · ${stage} · 已读取 ${cache.snapshots||0} 次 · 自动重试 ${cache.retries||0} 次`));
      if(cache.error)body.append(node('p',cache.error,'route-error'));
      if(cache.note&&cache.note!==route.note)body.append(node('p',cache.note,'muted'));
      for(const [name,reason] of Object.entries(cache.failures||{}))body.append(node('p',`${name}：${reason}`,'route-error'));
      if(cache.health_note)body.append(node('p','来源配置读取失败：'+cache.health_note));
      if(cache.configured?.length)body.append(node('p','服务已配置：'+cache.configured.join('、')));
      if(cache.providers)body.append(node('p',`返回链接的来源：${cache.providers.join('、')||'暂无'}（筛选前 ${cache.raw_links||0} 条）`));
      body.append(node('p','上游未报告逐个来源的执行状态，未返回链接不代表失败。','muted'));
    }
    if(route.fallback)body.append(node('p','网页补搜：'+states[route.fallback]));
    if(routes[key]&&current&&!current.seed_unresolved){
      const retry=node('button','仅重搜'+label,'secondary retry-route');retry.type='button';
      retry.disabled=['running','queued'].includes(current.status);
      retry.onclick=()=>retryRoute(key,retry);body.append(retry);
    }
    body.append(node('p',`${route.resource_count||0} 个资源入口；候选数可能与其他路线重合。`));
    if(route.executed_queries){
      body.append(node('p',`已查询 ${route.executed_queries.length} / ${(route.queries||[]).length}`));
      if(route.channels){
        body.append(node('p','子渠道状态仅表示本轮公开索引查询；未匹配不代表平台没有资源。','muted'));
        const list=node('ul',undefined,'web-channels');
        for(const channel of Object.values(route.channels)){
          const item=node('li');const heading=node('div',undefined,'channel-heading');
          heading.append(node('strong',channel.label),node('span',states[channel.status]||channel.status,'badge '+(['partial','unavailable','skipped'].includes(channel.status)?'warning':'')));item.append(heading);
          item.append(node('p',`索引阶段 ${channel.count||0} 候选 · ${channel.resource_count||0} 资源入口 · 已查询 ${channel.executed_queries?.length||0} / ${channel.queries.length}`));
          if(channel.note)item.append(node('p',channel.note,'route-error'));
          const queries=node('ol');for(const query of channel.executed_queries||[])queries.append(node('li',query));item.append(queries);list.append(item);
        }
        body.append(list);
      }else{const list=node('ol');for(const query of route.executed_queries)list.append(node('li',query));body.append(list);}
    }
    else if(routes[key])body.append(node('p','旧记录未保存实际查询列表。'));
    const manual=manualRouteEntries(key,route,current);if(manual)body.append(manual);
    card.replaceChildren(summary,body);
  }
}
function resultCard(row) {
  const card=node('article',undefined,'result-card');const top=node('div',undefined,'result-top');const info=node('div',undefined,'result-info');info.append(link(row.title,row.url,'result-title'),node('span',new URL(row.url).hostname,'result-domain'));top.append(node('div',row.kind==='share'?'↧':row.kind==='file'?'▤':'↗','file-icon '+row.kind),info);card.append(top);
  const badges=node('div',undefined,'badges');for(const route of row.routes||[row.route])badges.append(node('span',labels[route]||route,'badge'));
  badges.append(node('span',row.kind==='share'?'网盘分享':row.kind==='file'?'文件入口':'来源线索','badge'));
  if(['share','file'].includes(row.kind))badges.append(node('span',row.content_match==='verified'?'内容已核实':'内容待核实','badge warning'));
  if(row.kind==='share')badges.append(node('span',validation[row.validation]||'未核实','badge '+(row.validation==='ok'?'ok':row.validation==='bad'?'bad':'warning')));
  if(row.match_level==='low')badges.append(node('span','低相关','badge warning'));
  if(row.source_type)badges.append(node('span',platforms[row.source_platform]||({forum:'论坛 / 帖子',channel:'频道 / 消息',social:'社交平台',page:'网页',share:'分享入口',file:'文件入口'})[row.source_type]||'网页','badge'));
  if(row.read_status==='login_required')badges.append(node('span','需要登录','badge warning'));
  if(['blocked','unavailable','error'].includes(row.read_status))badges.append(node('span','页面未读取','badge warning'));
  if(row.content_match==='page_keyword')badges.append(node('span','页面关键词匹配','badge'));
  card.append(badges);if(row.match_reasons?.length)card.append(node('p',row.match_reasons.join(' · '),'match-reasons'));if(row.snippet)card.append(node('p',row.snippet,'snippet'));
  if(row.password)card.append(node('p','提取码：'+row.password,'password'));
  if(row.validation_note)card.append(node('p',row.validation_note,'muted'));
  const bottom=node('div',undefined,'result-bottom');const path=node('details',undefined,'path');path.append(node('summary','查看发现路径 · '+(row.evidence?.length||0)+' 条来源'));
  path.dataset.detailKey='path-'+row.id;
  if(row.original_url)path.append(node('p','原始链接（已清理末尾标点）：'+row.original_url,'muted'));
  for(const chain of row.evidence||[]){const ol=node('ol');for(const step of chain){const li=node('li');li.append(step.url?link(step.label||step.url,step.url):node('span',step.label));ol.append(li);}path.append(ol);}
  const copy=node('button','复制链接 ↗','copy-button');
  const manual=node('div',undefined,'copy-manual');manual.hidden=true;
  const copyText=async(text,button,label)=>{
    notice();
    const field=node('textarea',undefined,'copy-field copy-buffer');
    field.value=text;field.readOnly=true;field.rows=3;field.setAttribute('aria-label','待复制的链接和提取码');
    card.append(field);field.focus();field.select();field.setSelectionRange(0,text.length);
    let copied=false;
    if(navigator.clipboard?.writeText){
      let timer;
      try{await Promise.race([navigator.clipboard.writeText(text),new Promise((_,reject)=>{timer=setTimeout(()=>reject(Error('clipboard timeout')),1200);})]);copied=true;}catch{}finally{clearTimeout(timer);}
    }
    if(!copied){field.focus();field.select();try{copied=document.execCommand('copy');}catch{}}
    if(copied){
      field.remove();manual.hidden=true;button.textContent='已复制';notice('已复制。');
      button.focus();setTimeout(()=>button.textContent=label,2500);
    }else{
      field.classList.remove('copy-buffer');manual.replaceChildren(node('p','自动复制未获浏览器允许。链接已选中，按 Ctrl+C（Mac 按 ⌘C）复制：'),field);
      manual.hidden=false;field.focus();field.select();field.setSelectionRange(0,text.length);
      button.textContent='重新复制';notice('自动复制失败，已在卡片下方展开可复制的内容。');
    }
  };
  copy.onclick=()=>copyText(row.url+(row.password?'\n提取码：'+row.password:''),copy,'复制链接 ↗');
  bottom.append(path,copy);
  if(row.password){
    const urlCopy=node('button','复制网址','copy-button'),codeCopy=node('button','复制提取码','copy-button');
    urlCopy.onclick=()=>copyText(row.url,urlCopy,'复制网址');codeCopy.onclick=()=>copyText(row.password,codeCopy,'复制提取码');bottom.append(urlCopy,codeCopy);
  }
  card.append(bottom,manual);return card;
}
function renderResults() {
  if(!current)return;
  const signature=JSON.stringify([current.id,current.status,current.candidates,current.manga_sources,current.manga_works,filter,$('#route-filter').value,$('#manga-result-sort')?.value]);if(signature===resultSignature)return;resultSignature=signature;
  let rows=current.candidates.filter(row=>(filter==='all'||(filter==='resource'?['share','file'].includes(row.kind):filter==='low'?row.match_level==='low':row.kind==='clue'&&row.match_level!=='low'))&&($('#route-filter').value==='all'||(row.routes||[row.route]).includes($('#route-filter').value)));
  $('#total-count').textContent=current.candidates.length;
  $('#resource-count').textContent=current.candidates.filter(r=>['share','file'].includes(r.kind)).length;
  $('#low-count').textContent=current.candidates.filter(r=>r.match_level==='low').length;
  if(current.kind==='manga'){$('#results').replaceChildren(...MangaUI.render(current,rows,filter));return;}
  if(rows.length){
    const sections=[];const groups=[['verified','内容已核实',r=>r.content_match==='verified'&&r.match_level!=='low'],['resource','待核实入口',r=>['share','file'].includes(r.kind)&&r.content_match!=='verified'&&r.match_level!=='low'],['clue','来源线索',r=>r.kind==='clue'&&r.content_match!=='verified'&&r.match_level!=='low'],['low','低相关线索',r=>r.match_level==='low']];
    for(const [key,title,accept] of groups){
      const members=rows.filter(accept);if(!members.length)continue;
      const cacheKey=current.id+'-'+key;let section=groupCache.get(cacheKey);
      if(!section){section=node(key==='low'?'details':'section',undefined,'result-group');section.append(node(key==='low'?'summary':'h3',undefined,'group-heading'),node('div'));groupCache.set(cacheKey,section);}
      section.firstChild.textContent=title+' · '+members.length;
      if(key==='low'&&filter==='low')section.open=true;
      const cards=members.map(row=>{const cacheKey=current.id+'-'+row.key,signature=JSON.stringify(row);let saved=cardCache.get(cacheKey);if(!saved||saved.signature!==signature){const card=resultCard(row);if(saved){const opened=new Set([...saved.card.querySelectorAll('details[open]')].map(el=>el.dataset.detailKey));card.querySelectorAll('details').forEach(el=>el.open=opened.has(el.dataset.detailKey));}saved={signature,card};cardCache.set(cacheKey,saved);}return saved.card;});
      syncChildren(section.lastChild,cards);sections.push(section);
    }
    syncChildren($('#results'),sections);return;
  }
  const failed=current.status==='error'&&!current.candidates.length;
  const empty=node('div',undefined,'empty');empty.append(node('div',current.status==='running'?'⌁':'⌕','empty-icon'),node('h3',current.status==='running'?'正在搜索与跟进线索…':failed?'本轮搜索失败，未获得结果':'当前筛选下没有候选'),node('p',current.status==='running'?'结果会逐步出现，可在右侧查看执行过程。':failed?'查询失败不代表没有资源。请展开路线查看错误后重试。':'请结合每条路线的执行状态判断，也可以换一个名称重试。'));
  if(!['running','queued'].includes(current.status)&&!current.candidates.length){
    const task=current,retry=node('button','重新查找','secondary');
    retry.onclick=()=>{$('#query').value=task.query;$('#author').value=task.author||'';$('#aliases').value=(task.aliases||[]).join('，');document.querySelector(`[name=kind][value=${task.kind}]`).checked=true;MangaUI.restore(task);$('#search-form').requestSubmit();};
    empty.append(retry);
  }
  $('#results').replaceChildren(empty);
}
function syncChildren(parent,children){children.forEach((child,index)=>{if(parent.children[index]!==child)parent.insertBefore(child,parent.children[index]||null);});while(parent.children.length>children.length)parent.lastElementChild.remove();}
function renderTask(task) {
  window.history.replaceState(null,'','#'+task.id);
  current=task;selectedId=task.id;$('#task-heading').hidden=false;$('#task-title').textContent=task.query;$('#task-state').textContent=states[task.status]||task.status;
  MangaUI.onTask(task);
  const entries=task.candidates.filter(r=>['share','file'].includes(r.kind)).length,verified=task.candidates.filter(r=>r.content_match==='verified').length;
  $('#task-meta').textContent=task.kind==='manga'?`漫画 · ${task.manga?.mode==='topic'?'按题材发现':'指定作品'} · ${task.manga_works?.length||0} 部候选作品 · ${task.candidates.filter(r=>r.manga?.page_type==='tag_list').length} 个分类入口 · ${task.budget.pages_read} 个页面已跟进`:`${task.kind==='novel'?'小说':'学习资料'} · ${entries} 个资源入口 · ${verified} 个内容已核实 · ${task.budget.pages_read} 个页面已跟进`;
  const shares=task.candidates.filter(r=>r.kind==='share').length;
  $('#task-meta').textContent+=` · 网盘分享 ${shares} · 文件 ${entries-shares} · 网页线索 ${task.candidates.length-entries}`;
  if(task.mode)$('#task-state').textContent+=` · ${{quick:'快速',standard:'标准',deep:'深度'}[task.mode]}${task.retry_route?' · 单独重搜'+labels[task.retry_route]:''}`;
  $('#export').href=`/api/tasks/${task.id}/export`;const active=['queued','running'].includes(task.status);$('#cancel').hidden=!active;$('#check').disabled=active||!task.candidates.some(r=>r.kind==='share');
  $('#activity-state').textContent=active?'执行中':'本机已保存';$('#activity-caption').textContent=active?'正在尝试不同入口，跟进主题相关的链接。':'展开路线卡片提示与发现路径，查看实际覆盖范围。';
  const elapsed=task.elapsed_seconds??(task.started_at?Math.max(0,Math.round((Date.now()-Date.parse(task.started_at))/1000)):null);
  $('#budget').textContent=(task.budget.time_limit?`上限 ${task.budget.time_limit} 秒 · `:'')+`页面跟进 ${task.budget.pages_read} / ${task.budget.page_limit} · 最多 ${task.budget.depth_limit} 层线索`+(elapsed!==null?` · 已用 ${elapsed} 秒`:'');
  renderRoutes(task.routes);renderResults();
  $('#events').replaceChildren(...task.events.slice(-18).reverse().map(event=>{const li=node('li',event.message);li.append(node('small',formatTime(event.time)+(event.route?' · '+labels[event.route]:'')));return li;}));
  if(task.error)notice(task.error);
  document.querySelectorAll('.history-item').forEach(el=>el.classList.toggle('active',el.dataset.id===task.id));
}
async function loadHistory() {try{const data=await api('/api/tasks');$('#history-count').textContent=data.tasks.length;if(!data.tasks.length)return;$('#history').replaceChildren(...data.tasks.map(task=>{const b=node('button',undefined,'history-item'+(task.id===selectedId?' active':''));b.dataset.id=task.id;b.append(node('strong',task.query),node('small',(states[task.status]||task.status)+' · '+task.count+' 个候选'));b.onclick=()=>selectTask(task.id);return b;}));}catch(error){notice(error.message);}}
async function selectTask(id,poll=false) {clearTimeout(pollTimer);if(!poll)notice();const version=++viewVersion;selectedId=id;taskRequest?.abort();taskRequest=new AbortController();try{const task=await api('/api/tasks/'+id,undefined,{signal:taskRequest.signal});if(version!==viewVersion||selectedId!==id)return;renderTask(task);if(['running','queued'].includes(task.status))pollTimer=setTimeout(()=>selectTask(id,true),1800);else await loadHistory();}catch(error){if(error.name!=='AbortError'&&version===viewVersion)notice(error.message);}}
$('#search-form').onsubmit=async(event)=>{event.preventDefault();clearTimeout(pollTimer);taskRequest?.abort();const version=++viewVersion;notice();$('#submit').disabled=true;try{const body={mode:$('#search-mode').value,query:$('#query').value.trim(),kind:document.querySelector('[name=kind]:checked').value,author:$('#author').value.trim(),aliases:$('#aliases').value.split(/[,，]/).map(x=>x.trim()).filter(Boolean)};if(body.kind==='manga')body.manga=MangaUI.options();const task=await api('/api/tasks',body);if(version!==viewVersion){await loadHistory();return;}$('.options').open=false;renderTask(task);await loadHistory();if(version===viewVersion)selectTask(task.id);}catch(error){if(version===viewVersion)notice(error.message);}finally{$('#submit').disabled=false;}};
$('#cancel').onclick=async()=>{try{await api(`/api/tasks/${current.id}/cancel`,{});notice('已请求停止，当前上游请求结束后停止跟进。');}catch(error){notice(error.message);}};
$('#check').onclick=async()=>{const id=current.id,version=viewVersion;$('#check').disabled=true;$('#check').textContent='正在检查…';try{const task=await api(`/api/tasks/${id}/check`,{});if(version!==viewVersion||selectedId!==id)return;renderTask(task);notice('已更新链接状态。链接有效不代表内容完整或完全匹配。');}catch(error){if(version===viewVersion)notice(error.message);}finally{$('#check').textContent='检查网盘链接';$('#check').disabled=!current||['running','queued'].includes(current.status)||!current.candidates.some(r=>r.kind==='share');}};
document.querySelectorAll('[data-filter]').forEach(button=>button.onclick=()=>{filter=button.dataset.filter;document.querySelectorAll('[data-filter]').forEach(b=>b.classList.toggle('selected',b===button));renderResults();});
$('#route-filter').onchange=renderResults;
document.querySelectorAll('[data-example]').forEach(button=>button.onclick=()=>{$('#query').value=button.dataset.example;document.querySelector(`[name=kind][value=${button.dataset.kind}]`).checked=true;MangaUI.changeKind();$('#query').focus();});
$('#new-search').onclick=()=>{clearTimeout(pollTimer);++viewVersion;taskRequest?.abort();current=null;selectedId=null;filter='all';resultSignature='';cardCache.clear();groupCache.clear();window.history.replaceState(null,'',location.pathname);$('#route-filter').value='all';MangaUI.onTask({kind:'novel',id:null});document.querySelectorAll('[data-filter]').forEach(b=>b.classList.toggle('selected',b.dataset.filter==='all'));$('#routes').replaceChildren();$('#query').value='';$('#author').value='';$('#aliases').value='';$('#task-heading').hidden=true;renderRoutes();$('#total-count').textContent='0';$('#resource-count').textContent='0';$('#low-count').textContent='0';$('#results').replaceChildren(node('div','输入新名称，开始下一次查找。','empty'));$('#events').replaceChildren(node('li','提交后查看搜索过程','waiting-event'));$('#activity-state').textContent='等待开始';$('#budget').textContent='公开来源优先 · 有限深度跟进';notice();$('#query').focus();};
$('#close-tools').onclick=()=>$('#tools-dialog').close();
let proxyBusy=false;
function proxyMessage(text,error=false){const el=$('#proxy-message');el.textContent=text;el.classList.toggle('proxy-error',error);}
function setProxyBusy(busy){proxyBusy=busy;['proxy-address','proxy-detect','proxy-test','proxy-save','proxy-candidates'].forEach(id=>{$('#'+id).disabled=busy;});}
async function loadProxySettings(){
  try{const data=await api('/api/proxy');$('#proxy-address').value=data.telegram_proxy||'';proxyMessage(data.application.message,data.application.state==='restart_required');}
  catch(error){proxyMessage(error.message,true);}
}
async function proxyAction(action){
  if(proxyBusy)return;
  setProxyBusy(true);proxyMessage(action==='detect'?'正在检测本机代理并测试 Telegram，通常需要几秒…':action==='test'?'正在测试 Telegram 连接…':'正在保存并应用，PanSou 可能需要数秒重启…');
  try{
    const body=action==='detect'?{}:{telegram_proxy:$('#proxy-address').value.trim()};
    const data=await api('/api/proxy'+(action==='save'?'':'/'+action),body);
    if(action==='detect'){
      const select=$('#proxy-candidates');
      select.replaceChildren(node('option','选择检测到的代理（尚未保存）'));
      select.firstElementChild.value='';
      data.candidates.forEach(item=>{const option=node('option',`${item.url} · ${item.reachable?'Telegram 可访问':'连接未通过'} · ${item.sources.join('、')}`);option.value=item.url;select.append(option);});
      select.hidden=!data.candidates.length;
      if(data.selected){$('#proxy-address').value=data.selected;select.value=data.selected;}
      proxyMessage(data.message,!data.selected);
    }else if(action==='test'){
      proxyMessage(data.message,!data.reachable);
    }else{
      $('#proxy-address').value=data.telegram_proxy||'';
      proxyMessage(data.application.message,data.application.state!=='applied');
      refreshTools();
    }
  }catch(error){proxyMessage(error.message,true);}
  finally{setProxyBusy(false);}
}
$('#proxy-detect').onclick=()=>proxyAction('detect');
$('#proxy-test').onclick=()=>proxyAction('test');
$('#proxy-save').onclick=()=>proxyAction('save');
$('#proxy-candidates').onchange=event=>{if(event.target.value){$('#proxy-address').value=event.target.value;proxyMessage('已填入地址，请测试连接后保存并应用。');}};
async function refreshTools(){try{const data=await api('/api/status');$('#tools-list').replaceChildren(...data.services.map(tool=>{const row=node('div',undefined,'tool-row');row.append(node('strong',tool.name),node('span',serviceStates[tool.state]||tool.state,'badge'),node('p',tool.message));return row;}));}catch(error){$('#tools-list').textContent=error.message;}}
$('#tools-button').onclick=()=>{$('#tools-dialog').showModal();refreshTools();if(!proxyBusy)loadProxySettings();};
MangaUI.init();renderRoutes();loadHistory();
if (/^#[a-f0-9]{32}$/.test(location.hash)) selectTask(location.hash.slice(1));
