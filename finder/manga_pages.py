"""Conservative public-page enrichment and links from manga category lists."""
from copy import deepcopy
from html.parser import HTMLParser
import re
from urllib.parse import urljoin, urlsplit
from .manga import progress_from_text, contains, search_terms, normalized
from .model import now
from .parsing import PageParser


class EntryParser(HTMLParser):
    """Collect scoped reading clues; scripts and recommendations supply no evidence."""
    void = {'area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack, self.links, self.text, self.reader_text = [], [], [], []
        self.title, self.heading, self.active = '', '', None
        self.images, self.reader, self.password = 0, False, False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        marker = attrs.get('class','')+' '+attrs.get('id','')
        blocked = any(x[1] for x in self.stack) or tag in {'script','style','aside','nav','header','footer'} or bool(re.search(r'(?:^|[\s_-])(?:ads?|advertisement|sponsored|related|recommend\w*|sidebar)(?:$|[\s_-])',marker,re.I))
        reader = not blocked and (any(x[2] for x in self.stack) or bool(re.search(r'(?:^|[\s_-])(?:reader|reading-content|chapter-content|comic-pages|page-break)(?:$|[\s_-])',marker,re.I)))
        if not blocked:
            self.reader = self.reader or reader
            self.password = self.password or tag=='input' and attrs.get('type','').lower()=='password'
            if tag=='img' and reader and any(attrs.get(k) for k in ('src','data-src','data-original')):
                self.images += 1
            if tag=='a' and attrs.get('href'):
                self.active = {'url':attrs['href'],'text':''}
        if tag not in self.void:
            self.stack.append((tag,blocked,reader))

    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        if tag not in self.void:
            self.handle_endtag(tag)

    def handle_endtag(self,tag):
        if tag=='a' and self.active:
            self.links.append(self.active)
            self.active=None
        for i in range(len(self.stack)-1,-1,-1):
            if self.stack[i][0]==tag:
                del self.stack[i:]
                break

    def handle_data(self,data):
        if any(x[1] for x in self.stack):
            return
        if any(x[0]=='title' for x in self.stack):
            self.title += data
        if any(x[0]=='h1' for x in self.stack):
            self.heading += data
        self.text.append(data)
        if any(x[2] for x in self.stack):
            self.reader_text.append(data)
        if self.active:
            self.active['text'] += data


def entry_check(row, html, url, task):
    parser=EntryParser()
    parser.feed(html)
    meta=row.get('manga') or {}
    names=([meta.get('title') or row.get('title',''), *meta.get('aliases',[])] if task.get('manga',{}).get('mode')=='topic' or not task.get('query') else [*search_terms(task),*meta.get('aliases',[])])
    names=[n for n in names if n and not n.startswith(('http://','https://'))]
    owned=any(contains(parser.title,n) for n in names)
    heading_owned=any(contains(parser.heading,n) for n in names)
    chapter_title=bool(re.search(r'\b(?:chapter|ch\.)\s*\d|第\s*\d+\s*[话話章回]',parser.title,re.I))
    def meaningful_heading(text):
        residual=re.sub(r'\b(?:chapter|ch\.?)\s*\d+(?:\.\d+)?|第\s*\d+\s*[话話章回]|\b(?:read|reading|reader|manga|manhwa|manhua|comics?|online|for|free|home|welcome)\b|首页|免费|在线|阅读|漫画|最新|章节|欢迎|大全|推荐','',text,flags=re.I)
        residual=normalized(residual)
        site=normalized((urlsplit(url).hostname or '').split('.')[0])
        return len(residual)>2 and residual not in {site,normalized(row.get('provider',''))}
    check={'url':url,'checked_at':now(),'state':'unverified','cost':'unknown','images_verified':False,
           'note':'仅检查公开网页结构，未加载或验证漫画图片。'}
    text=' '.join(parser.text)
    if parser.password or re.search(r'sign\s*in\s+to\s+read|log\s*in\s+to\s+read|登录后(?:阅读|查看)|请先登录',text,re.I):
        check.update(state='login_required',note='需要登录，请打开原网页继续。')
    elif re.search(r'just a moment|verify you are human|checking your browser|人机验证|安全验证',parser.title,re.I):
        check.update(state='unverified',note='页面要求浏览器验证，请打开原网页继续。')
    elif meta.get('page_type')=='tag_list':
        pass
    elif parser.title.strip() and names and not owned and not heading_owned and (chapter_title and meaningful_heading(parser.title) or parser.images and meaningful_heading(parser.heading)):
        check.update(state='mismatch',note='页面标题与目标作品不一致，未采用其进度或免费声明。')
    elif owned:
        chapter=chapter_title
        scoped=parser.title+' '+' '.join(parser.reader_text)
        paid=re.search(r'本章(?:需|须|需要)付费|购买本章|解锁本章|purchase this chapter|unlock this chapter|pay to read',scoped,re.I)
        free=re.search(r'本章免费阅读|this chapter is free|read this chapter for free',scoped,re.I)
        if chapter and paid:
            check.update(state='paywall',cost='paid',cost_evidence=paid.group())
        elif chapter and parser.images:
            check['state']='chapter_page'
            if free:
                check.update(cost='claimed_free',cost_evidence=free.group())
        elif not chapter:
            host=urlsplit(url).hostname
            slug=urlsplit(row['url']).path.rstrip('/').split('/')[-1]
            for anchor in parser.links:
                target=urljoin(url,anchor['url']); p=urlsplit(target)
                title=anchor['text'].strip()
                generic=bool(re.fullmatch(r'(?:chapter|ch\.?)\s*\d+(?:\.\d+)?|第?\s*\d+(?:\.\d+)?\s*[话話章回](?:.*)?',title,re.I))
                if p.scheme not in {'http','https'} or p.hostname!=host or p.username or p.password or p.port not in {None,80,443} or target==url:
                    continue
                if not generic and not (any(contains(title,n) for n in names) and re.search(r'chapter|第.*[话話章回]',title,re.I)):
                    continue
                named_path=re.search(r'/chapter/([^/]+)/\d',p.path,re.I)
                if generic and named_path and not named_path[1].isdigit() and named_path[1].casefold()!=slug.casefold():
                    continue
                check.update(state='directory',chapter_url=target)
                break
    return check


def inspect_page(row,html,url,task):
    parser=PageParser()
    parser.feed(html)
    meta=deepcopy(row.get('manga') or {})
    check=entry_check(row,html,url,task)
    meta.setdefault('entry_checks',{})[url]=check
    flags=[f for f in meta.get('quality_flags',[]) if f!='page_title_mismatch']
    if check['state']=='mismatch':
        flags.append('page_title_mismatch')
    meta['quality_flags']=flags
    links=[]
    title_terms=search_terms(task) if task.get('query') else [meta.get('title') or row.get('title','')]
    owned_title=any(t and contains(parser.title,t) for t in title_terms)
    if meta.get('page_type')=='work' and not meta.get('work_id') and owned_title and check['state'] not in {'mismatch','login_required'}:
        # Generic body text may contain recommendations for unrelated works.
        # Until a site has a dedicated directory adapter, only the page title
        # establishes chapter ownership; ambiguous body progress stays unknown.
        text=parser.title
        progress=progress_from_text(text)
        version=meta.get('version') or {}
        # A successful public page read establishes access to the page only.
        meta['version']={**version,**progress,'evidence_url':url}
    if meta.get('page_type')=='tag_list':
        host=urlsplit(url).hostname
        for anchor in parser.links:
            target=urljoin(url,anchor['url'])
            p=urlsplit(target)
            title=anchor['text'].strip()
            if p.scheme not in {'http','https'} or p.hostname!=host or len(title)<2:
                continue
            if not re.search(r'/(?:series|titles?|manga|manhwa|manhua|comics?|works?)(?:/|\?|$)',p.path,re.I):
                continue
            # Tag membership is inherited as a clue, not a confirmed work identity.
            links.append({'title':title,'url':target,'snippet':'来自标签列表：'+' / '.join(meta.get('tags',[])),
                          'provider':'tag-page-link','manga':{'title':title,'page_type':'work','identity':'possible',
                              'tags':meta.get('tags',[]),'tag_evidence':'parent_list','version':{'language':'unknown','access':'unknown'}}})
    return meta,links
