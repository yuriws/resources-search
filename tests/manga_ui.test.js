const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

function loadUI(copied=[],checks=[]) {
  const element = (tag, text) => ({tag, text, children:[], setAttribute(){},focus(){},select(){},remove(){},
    append(...children){for(const child of children)child.parentElement=this;this.children.push(...children);}});
  const context = {window:{}, URL, document:{querySelector(){return {value:'progress'};},execCommand(){return true;}}, node:element,
    resultCard:row=>element('card',row.title), link:text=>element('a',text),navigator:{clipboard:{async writeText(text){copied.push(text);}}},
    checkMangaEntry:async(...args)=>checks.push(args), notice(){}, setTimeout:(fn,ms)=>setTimeout(fn,ms).unref(), clearTimeout};
  vm.runInNewContext(fs.readFileSync('static/manga.js','utf8'),context);
  return context.window.MangaUI;
}
function texts(tree) {return tree.map(x=>[x.text,texts(x.children||[])].filter(Boolean).join(' ')).join(' ');}
const flatten=items=>items.flatMap(x=>[x,...flatten(x.children||[])]);

test('inspection submits the selected version and displays scoped states',async()=>{
  const checks=[],ui=loadUI([],checks),url='https://reader.example/bloom?lang=en';
  const task={id:'task',kind:'manga',status:'completed',manga:{mode:'work'},manga_works:[{title:'Bloom',rows:['one'],versions:[
    {row_id:'one',url,language:'en',entry_check:{state:'directory',chapter_state:'chapter_page',images_verified:false,chapter_url:'https://reader.example/chapter/1'}}]}]};
  const tree=ui.render(task,[{id:'one',manga:{page_type:'work'}}],'all');
  const button=flatten(tree).find(x=>x.tag==='button'&&x.text==='检查入口');
  assert.ok(button);
  await button.onclick();
  assert.deepEqual(checks,[['one',url]]);
  assert.match(texts(tree),/已发现目录/);
  assert.match(texts(tree),/已发现章节页/);
  assert.match(texts(tree),/图片未验证/);
});

test('low confidence results are folded and excluded from historical work cards',()=>{
  const ui=loadUI(),rows=[{id:'bad',title:'MIXED_TITLE',match_level:'low',manga:{page_type:'work'}}];
  const task={kind:'manga',manga:{},manga_works:[{title:'BAD_WORK',rows:['bad'],versions:[{row_id:'bad',url:'https://example.org/bad'}]}]};
  const tree=ui.render(task,rows,'all'),details=flatten(tree).find(x=>x.tag==='details'&&texts(x.children).includes('低可信候选'));
  assert.ok(details);
  assert.ok(!details.open);
  assert.ok(texts(details.children).includes('MIXED_TITLE'));
  assert.ok(!texts(tree).includes('BAD_WORK'));
});

test('historical versions rank free and reading entries before official pages',()=>{
  const ui=loadUI();
  const rows=[{id:'official',provider:'MangaDex external link',title:'Publisher',manga:{page_type:'work'}},
    {id:'md',provider:'MangaDex',title:'Directory',manga:{page_type:'work'}},
    {id:'free',title:'Free',manga:{page_type:'work'}}];
  const task={kind:'manga',manga:{mode:'work'},manga_works:[{title:'Bloom',rows:rows.map(r=>r.id),versions:[
    {row_id:'official',url:'https://publisher.example/book',source:'PUBLISHER',highest_chapter:100},
    {row_id:'md',url:'https://mangadex.org/title/one',source:'DIRECTORY',highest_chapter:40},
    {row_id:'free',url:'https://publisher.example/free',source:'FREE_OFFICIAL',entry_role:'official',cost:'free',cost_evidence:'Free chapters',highest_chapter:20}]}]};
  const rendered=texts(ui.render(task,rows,'all'));
  assert.ok(rendered.indexOf('FREE_OFFICIAL')<rendered.indexOf('DIRECTORY'));
  assert.ok(rendered.indexOf('DIRECTORY')<rendered.indexOf('PUBLISHER'));
  assert.ok(rendered.includes('是否免费待核实'));
  assert.ok(rendered.includes('免费阅读（有证据）'));
});

test('free claims stay unverified and work cards also use free priority',()=>{
  const ui=loadUI();
  const rows=[{id:'official',title:'Official',manga:{page_type:'work'}},
    {id:'claim',title:'Bloom 免费阅读',manga:{page_type:'work'}}];
  const task={kind:'manga',manga:{mode:'work'},manga_works:[
    {title:'OFFICIAL_WORK',identity:'source',rows:['official'],versions:[{row_id:'official',url:'https://publisher.example/book',entry_role:'official',chapter_count:100}]},
    {title:'CLAIMED_FREE_WORK',identity:'possible',rows:['claim'],versions:[{row_id:'claim',url:'https://reader.example/book',cost:'free',chapter_count:10}]}]};
  const rendered=texts(ui.render(task,rows,'all'));
  assert.ok(rendered.indexOf('CLAIMED_FREE_WORK')<rendered.indexOf('OFFICIAL_WORK'));
  assert.ok(rendered.includes('页面标称免费（待核实）'));
  assert.ok(!rendered.includes('免费阅读（有证据）'));
});

test('negative free statements and a Free book title stay unknown',()=>{
  const ui=loadUI();
  for(const title of ['Bloom no free chapters','Bloom non-free manga','Bloom 不提供免费阅读','Free Life Fantasy manga']){
    const rows=[{id:'one',title,manga:{page_type:'work'}}];
    const task={kind:'manga',manga:{mode:'work'},manga_works:[{title:'Bloom',rows:['one'],versions:[{row_id:'one',url:'https://example.org/book'}]}]};
    const rendered=texts(ui.render(task,rows,'all'));
    assert.ok(rendered.includes('是否免费待核实'),title);
    assert.ok(!rendered.includes('页面标称免费（待核实）'),title);
  }
});

test('official titles advertising free chapters remain unverified free candidates',()=>{
  const ui=loadUI();
  for(const title of ['Bloom 免费章节','Bloom 免费试读','Bloom 免费下拉式阅读']){
    const rows=[{id:'one',title,manga:{page_type:'work'}}];
    const task={kind:'manga',manga:{mode:'work'},manga_works:[{title:'Bloom',rows:['one'],versions:[{row_id:'one',entry_role:'official',url:'https://publisher.example/book'}]}]};
    const rendered=texts(ui.render(task,rows,'all'));
    assert.ok(rendered.includes('页面标称免费（待核实）'),title);
  }
});

test('filtered work does not reappear in other entries',()=>{
  const ui=loadUI();
  const task={kind:'manga',status:'completed',manga:{mode:'work'},manga_works:[]};
  const rows=[{id:'excluded',title:'Wrong language or chapter count',manga:{page_type:'work'}},
    {id:'discussion',title:'Reading discussion',manga:{page_type:'discussion'}},
    {id:'share',title:'Shared resource link',kind:'share',manga:{page_type:'work'}}];
  const rendered=texts(ui.render(task,rows,'all'));
  assert.ok(!rendered.includes(rows[0].title));
  assert.ok(rendered.includes(rows[1].title));
  assert.ok(rendered.includes(rows[2].title));
});

test('copy uses modern clipboard even when legacy command reports success',async()=>{
  const copied=[];
  const ui=loadUI(copied);
  const url='https://example.org/manga/bloom?language=en';
  const task={kind:'manga',status:'completed',manga:{mode:'work'},manga_works:[
    {title:'Bloom',rows:['one'],versions:[{row_id:'one',language:'en',url}]}]};
  const tree=ui.render(task,[{id:'one',manga:{page_type:'work'}}],'all');
  const flat=items=>items.flatMap(x=>[x,...flat(x.children||[])]);
  const button=flat(tree).find(x=>x.tag==='button');
  await button.onclick();
  assert.deepEqual(copied,[url]);
});
