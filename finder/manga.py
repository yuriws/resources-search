"""Manga discovery rules. Metadata and chapter listings never verify readable content."""
from copy import deepcopy
import re
import unicodedata
from urllib.parse import urlsplit
from .social import platform_for_url

LANGUAGES = {'zh':'简体中文', 'zh-hk':'繁体中文', 'ja':'日文', 'ko':'韩文', 'en':'英文',
             'fr':'法文', 'es':'西班牙文', 'es-la':'拉美西语', 'de':'德文', 'it':'意大利文',
             'pt-br':'巴西葡语', 'ru':'俄文', 'id':'印尼文', 'vi':'越南文', 'th':'泰文',
             'ar':'阿拉伯文', 'uk':'乌克兰文', 'tr':'土耳其文', 'pl':'波兰文', 'all':'所有可发现语言'}
TAGS = {
    "Girls' Love": ['百合', '百合漫画', 'Yuri', "Girls' Love", 'Girls Love', 'GL', '百合マンガ'],
    'Fantasy': ['奇幻','异世界','Fantasy','ファンタジー'],
    'Horror': ['恐怖','Horror','ホラー'], 'Romance':['恋爱','爱情','Romance','恋愛'],
    'Comedy':['搞笑','喜剧','Comedy','コメディ'], 'School Life':['校园','School Life','学園'],
    'Slice of Life':['日常','Slice of Life'], 'Action':['动作','Action','アクション'],
    'Adventure':['冒险','Adventure','冒険'], 'Mystery':['悬疑','推理','Mystery'],
    'Sci-Fi':['科幻','Sci-Fi','Science Fiction'], 'Historical':['历史','Historical'],
    'Drama':['剧情','Drama'], 'Oneshot':['单篇','短篇','Oneshot','One-shot'],
    "Boys' Love":['耽美','BL',"Boys' Love",'Boys Love','ボーイズラブ'],
}


def normalized(value):
    return ''.join(c for c in unicodedata.normalize('NFKC', str(value)).casefold() if c.isalnum())


def contains(text, term):
    if re.fullmatch(r'[A-Za-z ]{1,4}', term):
        return bool(re.search(r'(?<![a-z])' + re.escape(term) + r'(?![a-z])', text, re.I))
    return bool(normalized(term)) and normalized(term) in normalized(text)


def canonical_tag(tag):
    for key, aliases in TAGS.items():
        if normalized(tag) in {normalized(x) for x in aliases}:
            return key
    return tag.strip()


def tag_terms(tag):
    return TAGS.get(canonical_tag(tag), [tag.strip()])


def normalize_options(value=None):
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise ValueError('漫画选项必须是对象')
    out = {'mode':'work', 'languages':['all'], 'include_tags':[], 'exclude_tags':[],
           'status':'any', 'length':'any', 'min_chapters':0, 'sort':'progress'} | value
    for key, allowed in [('mode', {'work','topic'}), ('status', {'any','ongoing','completed','hiatus','cancelled'}),
                         ('length', {'any','long','short','oneshot'}), ('sort', {'progress','updated','completed','chinese','relevance'})]:
        if not isinstance(out[key], str) or out[key] not in allowed:
            raise ValueError('漫画筛选选项无效：' + key)
    languages = out['languages']
    if not isinstance(languages, list) or not 1 <= len(languages) <= 20 or any(not isinstance(x, str) or x not in LANGUAGES for x in languages):
        raise ValueError('请选择有效的漫画阅读语言')
    out['languages'] = ['all'] if 'all' in languages else list(dict.fromkeys(languages))
    for key in ('include_tags','exclude_tags'):
        items = out[key]
        if not isinstance(items, list) or len(items) > 5 or any(not isinstance(x,str) or not x.strip() or len(x)>40 for x in items):
            raise ValueError('包含和排除标签各最多5个，每个不超过40字')
        out[key] = list(dict.fromkeys(canonical_tag(x) for x in items))
    if isinstance(out['min_chapters'], bool) or not isinstance(out['min_chapters'], int) or not 0 <= out['min_chapters'] <= 10000:
        raise ValueError('最少话数须为0至10000的整数')
    return {k:out[k] for k in ('mode','languages','include_tags','exclude_tags','status','length','min_chapters','sort')}


def required_tags(task):
    options = task.get('manga') or {}
    return list(dict.fromkeys(([canonical_tag(task['query'])] if options.get('mode') == 'topic' else []) + options.get('include_tags', [])))


def search_terms(task):
    if task.get('manga', {}).get('mode') == 'topic':
        return list(dict.fromkeys(t for tag in required_tags(task) for t in tag_terms(tag)))
    return list(dict.fromkeys([task['query'], *task.get('aliases', []), *task.get('discovered_aliases', [])]))


def accepts(row, task):
    meta = row.get('manga') or {}
    text = str(row.get('title','')) + ' ' + str(row.get('snippet','')) + ' ' + ' '.join(meta.get('aliases',[]))
    options=task.get('manga') or {}
    exclusions=options.get('exclude_tags',[])
    if any(contains(text,t) for tag in exclusions for t in tag_terms(tag)):
        return False
    keys={canonical_tag(x) for x in meta.get('tags',[])}
    if keys and any(tag in keys for tag in exclusions):
        return False
    if keys and meta.get('page_type')!='tag_list' and any(tag not in keys for tag in options.get('include_tags',[])):
        return False
    if task.get('manga',{}).get('mode') == 'topic':
        tags = meta.get('tags', [])
        if tags:
            keys = {canonical_tag(x) for x in tags}
            if meta.get('page_type')=='tag_list':
                return any(x in keys for x in required_tags(task))
            if any(x in keys for x in task['manga'].get('exclude_tags', [])):
                return False
            return all(x in keys for x in required_tags(task))
        return any(contains(text,t) for t in tag_terms(task['query']))
    return any(contains(text,t) for t in search_terms(task)) or row.get('url') == task.get('seed_url')


def progress_from_text(text):
    # Explicit progress statements only; neither a volume nor a review's number is a chapter count.
    highest = re.findall(r'(?:更新至(?:第)?|更新到(?:第)?|第)\s*(\d+(?:\.\d+)?)\s*(?:话|話|章)', text, re.I)
    if not highest:
        highest = re.findall(r'\bChapter\s+(\d+(?:\.\d+)?)\b', text, re.I)
    return {'highest_chapter':max(map(float,highest)) if highest else None, 'chapter_count':None,
            'continuity':'unknown', 'evidence':text[:240] if highest else '', 'access':'unknown'}


def mixed_title(row, task):
    if task.get('manga',{}).get('mode') == 'topic' or (row.get('manga') or {}).get('identity') == 'source':
        return False
    terms=search_terms(task)
    parts=re.split(r'[_|｜]', row.get('title',''))
    if len(parts)<2 or not any(contains(p,t) for p in parts for t in terms):
        return False
    for part in parts:
        if any(contains(part,t) for t in terms) or not re.search(r'漫画|\bmanga\b|\bmanhwa\b|\bmanhua\b',part,re.I):
            continue
        # A site brand alone is not evidence of a second work. Require a
        # separate named work followed by an explicit reading claim.
        if not re.search(r'.{4,}(?:漫画|\bmanga\b|\bmanhwa\b|\bmanhua\b).*(?:免费|阅读|下拉|全集|完整版|在线看|\bread\b|\bfree\b|\bonline\b)',part,re.I):
            continue
        residual=re.sub(r'漫画|免费|在线|阅读|全文|全集|高清|完整版|版|下拉式|无删减|官网|官方网站|最新章节|资源|\bmanga\b|\bread\b|\bonline\b|\bfree\b|\bchapter\s*\d+\b|第\d+话', '', part, flags=re.I)
        if len(normalized(residual))>=4:
            return True
    return False


def assess_manga(row, task):
    meta = deepcopy(row.get('manga') or {})
    text = str(row.get('title','')) + ' ' + str(row.get('snippet',''))
    parts = urlsplit(row['url'])
    path = parts.path
    topic = task.get('manga',{}).get('mode') == 'topic'
    page_type = meta.get('page_type')
    host=parts.hostname or ''
    if not meta.get('work_id') and (host in {'baike.baidu.com','zhidao.baidu.com','agents.baidu.com'} or host.endswith('.wikipedia.org')):
        page_type='discussion'
    if not page_type:
        discussion = (platform_for_url(row['url']) and parts.hostname!='manga.bilibili.com'
                      or parts.hostname in {'tieba.baidu.com','t.me','telegram.me','zhidao.baidu.com','agents.baidu.com','baike.baidu.com'}
                      or (parts.hostname or '').endswith('.wikipedia.org')
                      or row.get('forum_evidence')
                      or re.search(r'/(?:reviews?|articles?|news|wiki|threads?|topics?)(?:/|$)',path,re.I)
                      or re.search(r'漫评|简评|解析|漫画推荐|求资源|求.{0,30}漫画|\breview\b',row.get('title',''),re.I))
        page_type = 'discussion' if discussion else 'tag_list' if re.search(r'/(?:tags?|genres?|categories|category)(?:/|$)',path,re.I) else 'work' if re.search(r'漫画|manga|manhwa|manhua|webtoon|comic|マンガ|만화|作品|第\d+话|chapter',text,re.I) else 'discussion'
    meta['page_type'] = page_type
    meta.setdefault('title', row.get('title',''))
    meta.setdefault('tags', [])
    meta.setdefault('identity', 'possible')
    meta.setdefault('original_language', 'unknown')
    meta.setdefault('version', {'language':'unknown','access':'unknown'})
    if page_type == 'work' and not meta.get('work_id'):
        meta['version'] = {**progress_from_text(text), **meta['version']}
    tag_evidence = 'source' if meta['tags'] else 'keyword' if topic else 'unknown'
    meta['tag_evidence'] = meta.get('tag_evidence',tag_evidence)
    flags=[x for x in meta.get('quality_flags',[]) if x!='mixed_titles']
    if mixed_title(row, task):
        flags.append('mixed_titles')
    meta['quality_flags']=flags
    meta['filter_unknown']=bool((task.get('manga',{}).get('include_tags') or topic) and meta['tag_evidence']!='source')
    video = bool(re.search(r'动画|动画版|动漫在线观看|\banime\b|\bepisode\s+\d+|\.mp4', text,re.I)) and not bool(re.search(r'漫画|\bmanga\b|\bcomic\b',text,re.I))
    priority = 12 if page_type in {'work','tag_list'} else 3
    score = 12 if meta.get('identity') == 'source' else 7 if tag_evidence == 'source' else 4
    conflict=bool(set(flags)&{'mixed_titles','page_title_mismatch'})
    return {'manga':meta, 'follow_priority':-10 if conflict else priority, 'score':score-12 if video or conflict else score,
            'match_level':'low' if video or conflict else 'related', 'match_reasons':(['标题混有其他作品，匹配度低'] if 'mixed_titles' in flags else ['实际页面标题与目标作品不符'] if conflict else [])+[
                '作品资料源匹配' if meta.get('identity') == 'source' else '标签来自资料源' if tag_evidence=='source' else '关键词线索，作品或标签待核实'],
            'media_type':'video' if video else 'manga', 'formats':[], 'source_type': 'page'}


def reading_entry(version, row):
    """Keep pricing evidence independent of page role and public HTML access."""
    v = dict(version)
    host = (urlsplit(v.get('url') or row['url']).hostname or '').lower()
    role = v.get('entry_role')
    if role not in {'reading_directory', 'official', 'reference'}:
        role = ('reading_directory' if host in {'mangadex.org', 'www.mangadex.org'} else
                'reference' if host in {'mangaupdates.com', 'www.mangaupdates.com'} else
                'official' if row.get('provider') in {'MangaDex external link', 'MangaDex official link'} else 'unknown')
    cost = v.get('cost', 'unknown')
    if cost not in {'free', 'free_partial', 'paid', 'claimed_free'} or not str(v.get('cost_evidence') or '').strip():
        cost = 'unknown'
        # Search titles are claims, never proof that chapters are free to read.
        title = row.get('title', '')
        if re.search(r'免费(?:在线|下拉式){0,2}(?:阅读|看|章节|试读)|\bread\s+(?:online\s+)?(?:for\s+)?free\b|\bfree\s+(?:online\s+)?(?:reading|chapters|manga)\b', title, re.I) and not re.search(r'(?:不|非|无)(?:支持|提供)?免费|\b(?:not|no|non)(?:[\s-]+(?:longer|available))?[\s-]+free\b', title, re.I):
            cost = 'claimed_free'
    return {**v, 'entry_role':role, 'cost':cost}


def reading_priority(v):
    cost = v.get('cost', 'unknown')
    if cost in {'free', 'free_partial', 'claimed_free'}:
        return {'free':0, 'free_partial':1, 'claimed_free':2}[cost]
    if cost == 'paid':
        return 6
    return 3 if v.get('entry_role') == 'reading_directory' else 5 if v.get('entry_role') in {'official', 'reference'} else 4


def group_works(rows, task):
    groups, references = {}, {}
    # Explicit source cross-references may connect providers; equal titles never do.
    for row in rows:
        meta=row.get('manga') or {}
        keys=meta.get('work_keys',[]) or ([meta['work_id']] if meta.get('work_id') else [])
        if keys:
            root=next((references[k] for k in keys if k in references), keys[0])
            for key in keys:
                references[key]=root
    for row in rows:
        meta=row.get('manga') or {}
        if meta.get('page_type') in {'tag_list','discussion'} or row.get('match_level')=='low' or row.get('kind') in {'share','file'}:
            continue
        raw_key=meta.get('work_id') or row.get('key') or row.get('id') or row['url']
        key=references.get(raw_key,raw_key)
        work=groups.setdefault(key, {'id':key,'title':meta.get('title') or row.get('title',''), 'aliases':[], 'authors':[],
                                    'original_language':meta.get('original_language','unknown'), 'status':meta.get('status','unknown'),
                                    'tags':[], 'versions':[], 'rows':[], 'identity':meta.get('identity','possible'),
                                    'progress':None,'chapter_count':None,'catalogue_chapter_count':None,'updated_at':'','filter_unknown':False})
        if meta.get('identity')=='source':
            work.update(identity='source', title=meta.get('title') or work['title'])
        for field in ('aliases','authors','tags'):
            work[field]=list(dict.fromkeys(work[field]+meta.get(field,[])))
        if work['original_language']=='unknown':
            work['original_language']=meta.get('original_language','unknown')
        if work['status']=='unknown':
            work['status']=meta.get('status','unknown')
        if meta.get('original_last_chapter') is not None:
            work['original_last_chapter']=meta['original_last_chapter']
        work['rows'].append(row.get('id'))
        work['filter_unknown']=work['filter_unknown'] or meta.get('filter_unknown',False)
        work['updated_at']=max(work['updated_at'],meta.get('updated_at') or '')
        versions=meta.get('versions') or [meta.get('version') or {'language':'unknown','access':'unknown'}]
        for version in versions:
            v={'url':row['url'],'source':row.get('provider') or urlsplit(row['url']).hostname, 'row_id':row.get('id'),
               'language':'unknown','highest_chapter':None,'chapter_count':None,'continuity':'unknown','access':'unknown', **version}
            v['read_status']=row.get('read_status','unread')
            check=meta.get('entry_checks',{}).get(v['url'])
            if check:
                v['entry_check']=deepcopy(check)
                v['cost']=check.get('cost','unknown')
                v['cost_evidence']=check.get('cost_evidence','')
                if check['state']=='directory' and v.get('entry_role') not in {'official','reference'}:
                    v['entry_role']='reading_directory'
            v=reading_entry(v, row)
            if check and (check['state'] in {'mismatch','login_required','unavailable'} or check.get('chapter_state') in {'mismatch','login_required','unavailable'}):
                v['cost']='unknown'
            if not any((x['url'],x['language'])==(v['url'],v['language']) for x in work['versions']):
                work['versions'].append(v)
        counts=[v['chapter_count'] for v in work['versions'] if v.get('chapter_count') is not None]
        if meta.get('chapter_count') is not None:
            counts.append(meta['chapter_count'])
            work['catalogue_chapter_count']=meta['chapter_count']
        work['chapter_count']=max(counts) if counts else None
        numbers=[v['highest_chapter'] for v in work['versions'] if v.get('highest_chapter') is not None]
        work['progress']=max(numbers) if numbers else None
    options=task.get('manga') or normalize_options()
    result=[]
    for work in groups.values():
        if options['languages'] != ['all']:
            work['versions']=[v for v in work['versions'] if v['language']=='unknown' or v['language'] in options['languages']]
            if not work['versions']:
                continue
        counts=[v['chapter_count'] for v in work['versions'] if v.get('chapter_count') is not None]
        work['chapter_count']=max(counts) if counts else work['catalogue_chapter_count']
        numbers=[v['highest_chapter'] for v in work['versions'] if v.get('highest_chapter') is not None]
        work['progress']=max(numbers) if numbers else None
        count=work['chapter_count']
        known_status=work['status']!='unknown'
        if options['status']!='any' and known_status and work['status']!=options['status']:
            continue
        if count is not None and count<options['min_chapters']:
            continue
        length=options['length']
        oneshot='Oneshot' in work['tags']
        if length=='oneshot' and work['tags'] and not oneshot:
            continue
        if count is not None and (length=='long' and count<30 or length=='short' and count>29):
            continue
        work['filter_unknown']=work['filter_unknown'] or bool((options['min_chapters'] or length!='any') and count is None or options['status']!='any' and not known_status or any(v['language']=='unknown' for v in work['versions']) and options['languages']!=['all'])
        work['versions'].sort(key=lambda v:(reading_priority(v), -(v.get('highest_chapter') if v.get('highest_chapter') is not None else -1)))
        result.append(work)
    sort=options['sort']
    def order(w):
        extra=w['updated_at'] if sort=='updated' else w['status']=='completed' if sort=='completed' else any(v['language'] in {'zh','zh-hk'} for v in w['versions']) if sort=='chinese' else 0
        return (-min(reading_priority(v) for v in w['versions']),w['identity']=='source',extra,w['chapter_count'] is not None,w['chapter_count'] or 0,w['progress'] is not None,w['progress'] or 0)
    return sorted(result,key=order,reverse=True)
