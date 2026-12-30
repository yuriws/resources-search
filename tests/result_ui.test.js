const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const source=fs.readFileSync('static/app.js','utf8');
const flat=items=>items.flatMap(x=>[x,...flat(x.children||[])]);

test('share offers separate cleaned URL and extraction-code copying',async()=>{
  const copied=[];
  const node=(tag,text)=>({tag,text,dataset:{},children:[],classList:{remove(){}},append(...children){this.children.push(...children);},focus(){},select(){},setSelectionRange(){},setAttribute(){},remove(){}});
  const context={node,URL,link:(text,url)=>node('a',text),labels:{},validation:{},platforms:{},notice(){},
    navigator:{clipboard:{async writeText(text){copied.push(text);}}},document:{execCommand(){throw Error('legacy denied');}},setTimeout,clearTimeout};
  vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('function resultCard('),source.indexOf('function renderResults(')),context);
  const row={id:'one',title:'Bloom',kind:'share',url:'https://pan.baidu.com/s/one?pwd=zkhp',password:'zkhp',original_url:'https://pan.baidu.com/s/one?pwd=zkhp】'};
  const card=context.resultCard(row),buttons=flat([card]).filter(x=>x.tag==='button');
  for(const label of ['复制网址','复制提取码']){
    const b=buttons.find(x=>x.text===label);assert.ok(b,label);await b.onclick();
  }
  assert.deepEqual(copied,[row.url,row.password]);
  assert.ok(flat([card]).some(x=>String(x.text).includes(row.original_url)));
});

test('inspection response cannot replace a different task view',async()=>{
  let finish;const result=new Promise(resolve=>finish=resolve),renders=[];
  const context={current:{id:'one'},selectedId:'one',viewVersion:1,api:()=>result,renderTask:t=>renders.push(t),notice(){}};
  vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('async function checkMangaEntry('),source.indexOf('function formatTime(')),context);
  const pending=context.checkMangaEntry('row','https://example.org/one');
  context.current={id:'two'};context.selectedId='two';context.viewVersion=2;
  finish({id:'one'});await pending;
  assert.deepEqual(renders,[]);
});

test('late inspection response cannot overwrite newer checks in the same task',async()=>{
  const finishes=[];
  const context={current:{id:'one'},selectedId:'one',viewVersion:1,api:()=>new Promise(resolve=>finishes.push(resolve)),notice(){}};
  context.renderTask=task=>context.current=task;
  vm.createContext(context);
  vm.runInContext(source.slice(source.indexOf('async function checkMangaEntry('),source.indexOf('function formatTime(')),context);
  const a=context.checkMangaEntry('row','https://example.org/a'),b=context.checkMangaEntry('row','https://example.org/b');
  finishes[1]({id:'one',manga_check_revision:2,checks:['a','b']});await b;
  finishes[0]({id:'one',manga_check_revision:1,checks:['a']});await a;
  assert.deepEqual(context.current.checks,['a','b']);
});

test('disk status separates collection, timeout, empty and successful rounds',()=>{
  const ctx={states:{cancelled:'已停止'}};
  vm.runInNewContext(source.slice(source.indexOf('function routeTitle('),source.indexOf('async function retryRoute(')),ctx);
  const title=(status,pansou,shares=0)=>ctx.routeTitle({status,pansou},true,shares);
  assert.equal(title('running',{polling:true}),'等待上游 · 后台收集');
  assert.equal(title('running',{state:'retrying'}),'超时重试中');
  assert.equal(title('partial',{state:'error',error:'请求超时'}),'PanSou 请求超时');
  assert.equal(title('found',{state:'poll_limit'}),'未找到网盘链接');
  assert.equal(title('found',{state:'budget_exhausted'},1),'本轮完成');
  assert.equal(title('unavailable',{state:'error'}),'PanSou 不可用');
  assert.equal(title('cancelled',{polling:true}),'已停止');
});
