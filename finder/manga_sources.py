"""Bounded, read-only manga catalogue adapters. No chapter images are fetched."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
import re
import time
from urllib.parse import urlencode, urlsplit

from .manga import canonical_tag, normalized, required_tags, search_terms
from .model import ConnectorError, now
from .network import request_json

MD = 'https://api.mangadex.org'
MU = 'https://api.mangaupdates.com/v1'


def number(value):
    return float(value) if re.fullmatch(r'\d+(?:\.\d+)?',str(value or '')) else None


def public_link(value):
    if not isinstance(value,str):
        return ''
    try:
        p=urlsplit(value)
        if p.scheme not in {'https','http'} or not p.hostname or p.username or p.password or p.port not in {None,80,443}:
            return ''
        return value
    except ValueError:
        return ''


def parse_mangadex(item):
    a=item.get('attributes') or {}
    ident=str(item['id'])
    all_titles=[a.get('title') or {}, *a.get('altTitles',[])]
    aliases=list(dict.fromkeys(str(v) for obj in all_titles for v in obj.values() if isinstance(v,str) and v.strip()))
    title=next((obj[k] for k in ('zh','zh-hk','en') for obj in all_titles if obj.get(k)),aliases[0] if aliases else ident)
    authors=list(dict.fromkeys(r.get('attributes',{}).get('name') for r in item.get('relationships',[]) if r.get('type') in {'author','artist'} and r.get('attributes',{}).get('name')))
    keys=['md:'+ident]
    links=a.get('links') or {}
    if re.fullmatch(r'[a-z0-9]{6,10}',str(links.get('mu',''))):
        keys.append('mu:'+str(int(links['mu'],36)))
    meta={'work_id':keys[0],'work_keys':keys,'title':title,'aliases':aliases,'authors':authors,
          'original_language':a.get('originalLanguage','unknown'),'status':a.get('status','unknown'),
          'original_last_chapter':number(a.get('lastChapter')),
          'tags':[t.get('attributes',{}).get('name',{}).get('en','') for t in a.get('tags',[])],
          'available_languages':a.get('availableTranslatedLanguages') or [],'updated_at':a.get('updatedAt',''),
          'page_type':'work','identity':'possible','numbering_reset':bool(a.get('chapterNumbersResetOnNewVolume')),
          'tag_evidence':'source','version':{'language':'unknown','access':'unverified','entry_role':'reading_directory'}}
    description=a.get('description') or {}
    snippet=next((description[k] for k in ('zh','zh-hk','en') if description.get(k)),'')[:700]
    rows=[{'title':title,'url':'https://mangadex.org/title/'+ident,'snippet':snippet,'provider':'MangaDex','manga':meta}]
    for field,language,label in [('raw',meta['original_language'],'原作入口'),('engtl','en','英文发行入口')]:
        url=public_link(links.get(field))
        if url:
            external=deepcopy(meta)
            external['version']={'language':language,'access':'unknown','entry_role':'official','evidence':'MangaDex 作品资料中的 '+field+' 链接；页面及当前进度尚未核实'}
            rows.append({'title':title+' · '+label,'url':url,'snippet':snippet,'provider':'MangaDex external link','manga':external})
    for field, entries in (a.get('officialLinks') or {}).items():
        # Future API shapes are not assumed to establish a translation language.
        if isinstance(entries,str) and public_link(entries):
            external=deepcopy(meta)
            external['version']={'language':'unknown','access':'unknown','entry_role':'official','evidence':'作品资料中的官方链接，语言未核实'}
            rows.append({'title':title+' · '+str(field),'url':entries,'snippet':snippet,'provider':'MangaDex official link','manga':external})
    return rows


def parse_aggregate(payload, reset=False):
    volumes=payload.get('volumes') or {}
    unique=set()
    for volume in volumes.values() if isinstance(volumes,dict) else volumes:
        chapters=volume.get('chapters') or {}
        for c in chapters.values() if isinstance(chapters,dict) else chapters:
            n=number(c.get('chapter'))
            if n is not None:
                unique.add((str(volume.get('volume','')),n) if reset else ('',n))
    ns={x[1] for x in unique}
    highest=max(ns) if ns and not reset else None
    integers={int(n) for n in ns if n.is_integer() and n>0}
    gaps=bool(integers and max(integers)<=10000 and len(integers)<max(integers))
    return {'highest_chapter':highest,'chapter_count':len(unique) if unique else None,
            'continuity':'gaps' if gaps and not reset else 'unknown','access':'unverified',
            'evidence':'MangaDex 章节目录去重后的编号条目；不代表免费可读或完整。' + ('此作品按卷重新编号，最高话数不可跨卷比较。' if reset else '')}


def parse_mangaupdates(payload):
    rows=[]
    for hit in (payload.get('results') or [])[:12]:
        r=hit.get('record') or {}
        if r.get('type') not in {'Manga','Manhwa','Manhua','OEL','Doujinshi'} or not public_link(r.get('url')):
            continue
        title=r.get('title','')
        rows.append({'title':title,'url':r['url'],'snippet':re.sub('<[^>]+>',' ',r.get('description',''))[:700],
                     'provider':'MangaUpdates','manga':{
                         'work_id':'mu:'+str(r['series_id']),'title':title,'aliases':list(dict.fromkeys([title,hit.get('hit_title') or title])),
                         'tags':[x['genre'] for x in r.get('genres',[]) if x.get('genre')],
                         'page_type':'work','identity':'possible','tag_evidence':'source','original_language':'unknown',
                         'version':{'language':'unknown','access':'unverified','entry_role':'reference'}}})
    return rows


class MangaSources:
    def __init__(self, config=None):
        self.config=config or {}

    def discover(self, task, timeout=20, cancel_event=None):
        deadline=time.monotonic()+timeout
        result={'rows':[],'aliases':[],'sources':[],'resolved_query':task['query']}
        def call(url, data=None):
            if cancel_event is not None and cancel_event.is_set():
                raise ConnectorError('漫画查询已取消','cancelled')
            remaining=deadline-time.monotonic()
            if remaining<=0:
                raise ConnectorError('漫画资料查询预算已用完','unavailable')
            payload=request_json(url,data=data,timeout=min(7,remaining),cancel_event=cancel_event,
                                 request_headers={'User-Agent':'ResourceFinder/0.1','Accept':'application/json'},
                                 proxy=self.config.get('manga_proxy',self.config.get('telegram_proxy')))
            if not isinstance(payload,dict):
                raise ConnectorError('漫画资料源返回了无效结构','error')
            return payload

        def mangadex():
            options=task['manga']
            topic=options['mode']=='topic'
            query=[('limit',12),('includes[]','author'),('includes[]','artist'),('contentRating[]','safe'),('contentRating[]','suggestive')]
            tag_rows=[]
            if topic:
                catalogue=call(MD+'/manga/tag')
                tags={x['attributes']['name']['en']:x['id'] for x in catalogue.get('data',[])}
                required=required_tags(task)
                known=[x for x in required if x in tags]
                if not known or len(known)!=len(required):
                    return [],[], {'name':'MangaDex','status':'unsupported','note':'部分题材无对应标签，已保留网页搜索；没有以其他标签代替。'}
                for tag in known:
                    query.append(('includedTags[]',tags[tag]))
                    tag_rows.append({'title':tag+' · MangaDex 标签列表','url':'https://mangadex.org/tag/'+tags[tag],
                                     'snippet':tag+' manga tag list','provider':'MangaDex tags',
                                     'manga':{'page_type':'tag_list','tags':[tag],'tag_evidence':'source'}})
                for tag in options['exclude_tags']:
                    if tag in tags:
                        query.append(('excludedTags[]',tags[tag]))
                query.extend([('includedTagsMode','AND'),('order[followedCount]','desc')])
            else:
                query.append(('title',task['query']))
            if options['status']!='any':
                query.append(('status[]',options['status']))
            seed=task.get('seed_url','')
            match=re.search(r'^https?://(?:www\.)?mangadex\.org/title/([a-f0-9-]{36})(?:/|$)',seed,re.I)
            if match:
                payload={'data':[call(MD+'/manga/'+match[1]+'?includes[]=author&includes[]=artist')['data']]}
            else:
                payload=call(MD+'/manga?'+urlencode(query))
            items=payload.get('data') or []
            rows,aliases=[],[]
            for item in items:
                parsed=parse_mangadex(item)
                meta=parsed[0]['manga']
                exact=bool(match) or any(normalized(t)==normalized(term) for t in meta['aliases'] for term in search_terms(task))
                if exact and not topic:
                    # Only exact catalogue aliases may expand subsequent queries.
                    aliases.extend(meta['aliases'])
                for row in parsed:
                    row['manga']['identity']='source' if topic or exact else 'possible'
                rows.extend(parsed)
            # Query actual directory languages for a bounded set of matches. An
            # available-language catalogue field alone is not current progress.
            chosen=[r for r in rows if r.get('provider')=='MangaDex' and (topic or r['manga']['identity']=='source')][:4 if topic else 2]
            jobs=[]
            selected=options['languages']
            for row in chosen:
                langs=row['manga']['available_languages']
                langs=sorted(set(langs),key=lambda l:(l not in {'zh','zh-hk','ja','ko','en'},l))
                if selected!=['all']:
                    langs=[l for l in langs if l in selected]
                for lang in langs[:3 if topic else 8]:
                    jobs.append((row,lang))
            def progress(job):
                row,lang=job
                mid=row['manga']['work_id'].split(':',1)[1]
                p=call(MD+'/manga/'+mid+'/aggregate?'+urlencode({'translatedLanguage[]':lang}))
                return row,lang,parse_aggregate(p,row['manga']['numbering_reset'])
            progress_errors=[]
            if jobs:
                with ThreadPoolExecutor(max_workers=3) as pool:
                    for future in as_completed([pool.submit(progress,j) for j in jobs]):
                        try:
                            row,lang,p=future.result()
                            row['manga'].setdefault('versions',[]).append({**p,'language':lang,'source':'MangaDex chapter directory',
                                  'url':row['url']+'?tab=chapters&translatedLang='+lang,'observed_at':now()})
                        except (ConnectorError,ValueError,KeyError) as exc:
                            progress_errors.append(str(exc))
            # Retain unmeasured languages honestly as unknown-progress entries.
            for row in chosen:
                measured={v['language'] for v in row['manga'].get('versions',[])}
                for lang in row['manga']['available_languages']:
                    if lang not in measured and (selected==['all'] or lang in selected):
                        row['manga'].setdefault('versions',[]).append({'language':lang,'access':'unverified','evidence':'资料源列出该翻译语言，当前章节进度未读取'})
            note='公开作品资料；最多12部候选，题材前4部/指定前2部补充部分语言目录，非全站话数排行榜。'
            if progress_errors:
                note+=' 部分章节目录读取失败或预算用完。'
            return rows+tag_rows,aliases,{'name':'MangaDex','status':'partial' if progress_errors else 'ready','note':note}

        def mangaupdates():
            if task['manga']['mode']=='topic':
                return [],[],{'name':'MangaUpdates','status':'skipped','note':'题材模式使用网页发现和 MangaDex 标签；此来源仅补指定作品。'}
            payload=call(MU+'/series/search',{'search':task['query'],'perpage':12})
            rows=parse_mangaupdates(payload)
            aliases=[]
            for row in rows:
                if any(normalized(a)==normalized(t) for a in row['manga']['aliases'] for t in search_terms(task)):
                    row['manga']['identity']='source'
                    aliases.extend(row['manga']['aliases'])
            return rows,aliases,{'name':'MangaUpdates','status':'ready','note':'公开作品检索；不是阅读进度或可读性验证。'}

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures={pool.submit(fn):name for fn,name in [(mangadex,'MangaDex'),(mangaupdates,'MangaUpdates')]}
            for future in as_completed(futures):
                try:
                    rows,aliases,state=future.result()
                    result['rows'].extend(rows)
                    result['aliases'].extend(aliases)
                    result['sources'].append(state)
                except (ConnectorError,ValueError,KeyError,TypeError,AttributeError,IndexError) as exc:
                    result['sources'].append({'name':futures[future],'status':getattr(exc,'code','error'),'note':str(exc)[:240]})
        result['aliases']=list(dict.fromkeys(result['aliases']))[:35]
        return result
