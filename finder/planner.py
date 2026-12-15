from .model import ROUTES
from .social import SOCIAL_PLATFORMS
from . import manga as manga_rules


def build_web_channels(query, kind="novel", author="", aliases=None, manga=None, discovered_aliases=None):
    if kind == 'manga':
        options=manga_rules.normalize_options(manga)
        task={'query':query,'aliases':aliases or [],'discovered_aliases':discovered_aliases or [],'manga':options}
        terms=manga_rules.search_terms(task)
        if options['mode']=='topic':
            chosen=list(dict.fromkeys([query, *[t for t in terms if t in {"Girls' Love",'Yuri','Fantasy','Horror','Romance'}], *terms]))[:4]
            extra=' '.join(options['include_tags'])
            queries=[f'{t} {extra} manga genre tag 漫画 分类' for t in chosen]
        else:
            # Prefer CJK names and Latin aliases before filling other languages.
            extra=list(dict.fromkeys([*(aliases or []), *(discovered_aliases or [])]))
            latin=next((t for t in extra if t.isascii() and len(t)>3),'')
            japanese=next((t for t in extra if any('\u3040'<=c<='\u30ff' for c in t)),'')
            korean=next((t for t in extra if any('\uac00'<=c<='\ud7af' for c in t)),'')
            chosen=list(dict.fromkeys([query,latin,japanese,korean,*extra]))
            queries=[f'{t} {author} manga 漫画 chapters 原版' for t in chosen if t][:5]
        channels={'general':{'label':'漫画网页与跨语言发现','queries':queries}}
        for key,platform in SOCIAL_PLATFORMS.items():
            sites=' OR '.join('site:'+host for host in platform['domains'])
            channels[key]={'label':platform['label'],'queries':[f'{query} 漫画 manga ({sites})']}
        return channels
    term = query.strip().replace('"', " ")
    base = " ".join(x for x in [term, author.strip()] if x)
    resource = "电子书 全本" if kind == "novel" else "课程 教材 资料"
    general = [base] + [f"{x.strip()} {resource}" for x in aliases or [] if x.strip()] + [f"{term} {resource}"]
    channels = {"general": {"label": "普通网页", "queries": list(dict.fromkeys(general))}}
    for key, platform in SOCIAL_PLATFORMS.items():
        sites = " OR ".join("site:" + domain for domain in platform["domains"])
        if len(platform["domains"]) > 1:
            sites = "(" + sites + ")"
        hint = "电子书" if kind == "novel" else "资料"
        channels[key] = {"label": platform["label"], "queries": [f"{term} {hint} {sites}"]}
    return channels


def build_plan(query, kind="novel", author="", aliases=None, manga=None, discovered_aliases=None):
    if not isinstance(query, str) or not query.strip() or len(query) > 240:
        raise ValueError("请输入 1–240 字的书名或学习主题")
    if kind not in {"novel", "learning", "manga"}:
        raise ValueError("资源类型无效")
    if not isinstance(author, str) or len(author) > 100:
        raise ValueError("作者或讲师最多 100 字")
    if aliases is None:
        aliases = []
    if not isinstance(aliases, list) or len(aliases) > 3 or any(not isinstance(x, str) or len(x) > 100 for x in aliases):
        raise ValueError("最多填写 3 个别名，每个不超过 100 字")
    term = query.strip().replace('"', " ")
    base = " ".join(x for x in [term, author.strip()] if x)
    if kind == 'manga':
        channels=build_web_channels(query,kind,author,aliases,manga,discovered_aliases)
        return {'web':[q for c in channels.values() for q in c['queries']],
                'forum':[f'{base} 漫画 manga 论坛 forum',f'{term} 漫画 推荐 讨论'],
                'telegram':[f'site:t.me/s/ {term} manga',f'site:t.me {term} 漫画'],
                'tieba':[f'site:tieba.baidu.com/p/ {base} 漫画'],
                'drive':[f'{term} 漫画 CBZ PDF 网盘'],
                'aggregate':[f'{term} 漫画 manga 资源 聚合']}
    resource = "电子书 全本" if kind == "novel" else "课程 教材 资料"
    plans = {
        "web": [q for channel in build_web_channels(query, kind, author, aliases).values() for q in channel["queries"]],
        "forum": [f"{base} 论坛 {resource}", f"{term} 社区 分享"],
        "telegram": [f"site:t.me/s/ {term}", f"site:t.me {term} {resource}"],
        "tieba": [f"site:tieba.baidu.com/p/ {base}"],
        "drive": [f"{term} 网盘 {resource}"],
        "aggregate": [f"{term} 资源搜索 分享"],
    }
    return {route: list(dict.fromkeys(plans[route])) for route in ROUTES}
