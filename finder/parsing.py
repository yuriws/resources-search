from html import unescape
from html.parser import HTMLParser
import re
import unicodedata
from urllib.parse import urljoin, urlsplit, urlunsplit, parse_qsl, urlencode, unquote

DRIVES = {"pan.baidu.com": "baidu", "pan.quark.cn": "quark", "www.aliyundrive.com": "aliyun", "www.alipan.com": "aliyun", "alipan.com": "aliyun", "cloud.189.cn": "tianyi", "drive.uc.cn": "uc", "pan.xunlei.com": "xunlei", "www.123pan.com": "123", "www.123684.com": "123", "www.123865.com": "123", "115.com": "115", "115cdn.com": "115", "caiyun.139.com": "mobile"}
TRACKING = {"utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term", "spm", "from"}


def disk_type(url):
    return DRIVES.get((urlsplit(url).hostname or "").lower(), "")


def is_resource_file(url):
    return bool(re.search(r"\.(?:pdf|epub|txt|mobi|azw3|zip)$", urlsplit(url).path, re.I))


def route_for_url(url, fallback="web"):
    host = (urlsplit(url).hostname or "").lower()
    if disk_type(url):
        return "drive"
    if host in {"t.me", "telegram.me"}:
        return "telegram"
    if host == "tieba.baidu.com":
        return "tieba"
    return fallback


def clean_resource_url(url):
    """Remove surrounding prose without decoding or rebuilding signed URLs."""
    # HTML parsers already decode attributes. Decoding again here would turn
    # literal query names such as &copy= into HTML entities and break signatures.
    url = url.strip()
    while url:
        previous = url
        url = url.rstrip('。；，、！？”’】》〉」』')
        for opening, closing in [('(', ')'), ('[', ']'), ('（', '）'), ('【', '】')]:
            if url.endswith(closing) and url.count(closing) > url.count(opening):
                url = url[:-1]
        if disk_type(url):
            url = re.sub(r'(?:%E3%80%91|%EF%BC%89|%E3%80%82|%EF%BC%8C)$', '', url, flags=re.I)
        if url == previous:
            break
    return url


def canonical_url(url):
    parts = urlsplit(clean_resource_url(url))
    host = (parts.hostname or "").lower()
    if host == "telegram.me":
        host = "t.me"
    port = parts.port
    netloc = host if not port or (parts.scheme == "https" and port == 443) or (parts.scheme == "http" and port == 80) else f"{host}:{port}"
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if k.lower() not in TRACKING and not (host in DRIVES and k.lower() in {"pwd", "password", "passcode"})]
    path = parts.path or "/"
    if host == "t.me" and path.startswith("/s/"):
        path = path[2:]
    return urlunsplit((parts.scheme.lower(), netloc, path, urlencode(sorted(query)), ""))


def share_password(url):
    value = next((v for k, v in parse_qsl(urlsplit(clean_resource_url(url)).query) if k.lower() in {"pwd", "password", "passcode"}), "")
    return value.rstrip('。；，、！？”’】》〉」』）)]')


def merge_candidates(items):
    merged = {}
    for item in items:
        url = item.get("url", "")
        try:
            if urlsplit(url).scheme not in {"http", "https"} or not urlsplit(url).hostname:
                continue
            cleaned = clean_resource_url(url)
            key = canonical_url(cleaned)
        except (ValueError, TypeError):
            continue
        candidate = dict(item)
        candidate['url'] = cleaned
        if cleaned != url:
            candidate.setdefault('original_url', url)
        candidate["key"] = key
        candidate["password"] = (candidate.get("password") or share_password(cleaned)).rstrip('。；，、！？”’】》〉」』）)]')
        candidate["routes"] = list(dict.fromkeys(candidate.get("routes", []) + [candidate.get("route", "web")]))
        candidate.setdefault("validation", "unchecked")
        candidate.setdefault("evidence", [])
        if key not in merged:
            merged[key] = candidate
            continue
        existing = merged[key]
        if candidate.get('original_url'):
            existing.setdefault('original_url',candidate['original_url'])
        # A later route can reveal download evidence that a longer reading-page
        # title omitted. Keep distinct text observations for the next ranking pass.
        observations = []
        for text in (existing.get("title", ""), existing.get("snippet", ""), candidate.get("title", ""), candidate.get("snippet", "")):
            for fragment in text.splitlines():
                if fragment and fragment not in observations:
                    observations.append(fragment)
        existing["snippet"] = "\n".join(observations)
        # New discovery rows are unread/unchecked. They must not undo inspected
        # state; conversely, keep inspected state if it arrives after discovery.
        if existing.get("read_status", "unread") == "unread" and candidate.get("read_status", "unread") != "unread":
            for field in ("read_status", "content_match"):
                if field in candidate:
                    existing[field] = candidate[field]
        if existing.get("validation", "unchecked") == "unchecked" and candidate.get("validation", "unchecked") != "unchecked":
            for field in ("validation", "validation_note"):
                if field in candidate:
                    existing[field] = candidate[field]
        for source in candidate.get("provenance", []):
            if source not in existing.setdefault("provenance", []):
                existing["provenance"].append(source)
        if candidate.get("forum_evidence"):
            existing["forum_evidence"] = True
        existing["routes"] = list(dict.fromkeys(existing["routes"] + candidate["routes"]))
        for path in candidate["evidence"]:
            if path not in existing["evidence"]:
                existing["evidence"].append(path)
        if candidate["password"] and not existing["password"]:
            existing["password"] = candidate["password"]
        if len(candidate.get("title", "")) > len(existing.get("title", "")):
            existing["title"] = candidate["title"]
    return list(merged.values())


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.links, self.active = [], [], None
        self.skip = []
        self.in_title, self.title, self.has_password = False, "", False
        self.text_offset = 0
        self.forum_signals = set()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta" and attrs.get("name", "").lower() == "generator" and re.search(r"discuz|phpbb|xenforo|vbulletin|discourse|mybb|flarum", attrs.get("content", ""), re.I):
            self.forum_signals.add("generator")
        if tag == "form" and re.search(r"post|reply|search|forum|thread", attrs.get("action", ""), re.I):
            self.forum_signals.add("form")
        if re.search(r"(?:^|[\s_-])(?:postbody|postmessage|threadlist|topiclist|message-body)(?:$|[\s_-])", attrs.get("class", "") + " " + attrs.get("id", ""), re.I):
            self.forum_signals.add("structure")
        if tag == "input" and attrs.get("name", "").lower() in {"srchtxt", "search_keywords", "search_terms"}:
            self.forum_signals.add("form")
        if tag == "input" and attrs.get("type", "").lower() == "password":
            self.has_password = True
        if self.skip:
            if tag == self.skip[-1] or tag in {"script", "style", "nav", "footer", "header"}:
                self.skip.append(tag)
            return
        advertising = tag in {"div", "section", "aside"} and bool(re.search(r"(?:^|[\s_-])(?:ad|ads|advertisement|sponsored)(?:$|[\s_-])", attrs.get("class", "") + " " + attrs.get("id", ""), re.I))
        if advertising or tag in {"script", "style", "nav", "footer", "header"}:
            self.skip.append(tag)
            return
        if tag == "title":
            self.in_title = True
        if tag == "a" and attrs.get("href"):
            self.active = {"url": attrs["href"], "text": "", "offset": self.text_offset}
        if tag in {"p", "div", "article", "li", "br"}:
            self.parts.append("\n")
            self.text_offset += 1

    def handle_endtag(self, tag):
        if self.skip:
            if tag == self.skip[-1]:
                self.skip.pop()
            return
        if tag == "title":
            self.in_title = False
        if tag == "a" and self.active:
            self.links.append(self.active)
            self.active = None
        if tag in {"p", "div", "article", "li"}:
            self.parts.append("\n\n")
            self.text_offset += 2

    def handle_data(self, data):
        if self.skip:
            return
        if self.in_title:
            self.title += data
        if self.active:
            self.active["text"] += data
        self.parts.append(data)
        self.text_offset += len(data)


def _match_text(text):
    # Titles differ in width, book quotes and sentence punctuation. Preserve
    # technical notation such as C#, C++, paths and version numbers.
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(char for char in text if not char.isspace()
                   and (not unicodedata.category(char).startswith("P") or char in ".#/_-@"))


def relevant(text, terms):
    text = _match_text(text)
    return any(term and term in text for term in (_match_text(t) for t in terms))


def resource_links(text, terms, title=""):
    text = unescape(text).replace(r"\x0a", "\n").replace(r"\n", "\n")
    text = re.sub(r"https?%3[aA]%2[fF]%2[fF][^\s<>]+", lambda m: unquote(m.group()), text)
    links = []
    pattern = r'''https?://[^\s<>"'\[\]\\，。；）]+'''
    for paragraph in re.split(r"\n\s*\n", text):
        if not relevant(paragraph, terms):
            remainder = re.sub(pattern, "", paragraph)
            remainder = re.sub(r"(?:提取码|提取碼|密码|密碼|口令)\s*[:：]?\s*[a-zA-Z0-9]{4,8}", "", remainder)
            remainder = re.sub(r"下载链接|下载地址|网盘链接|百度网盘|夸克网盘|链接|地址|下载|资料|TXT|EPUB|PDF", "", remainder, flags=re.I)
            if not relevant(title, terms) or re.search(r"[A-Za-z\u4e00-\u9fff]", remainder):
                continue
        matches = list(re.finditer(pattern, paragraph))
        for index, match in enumerate(matches):
            original_url = match.group()
            url = clean_resource_url(original_url).rstrip(".,;:!?")
            try:
                is_resource = disk_type(url) or is_resource_file(url)
            except ValueError:
                continue
            if not is_resource:
                continue
            # A code after this link and before the next link belongs to this link.
            end = matches[index + 1].start() if index + 1 < len(matches) else len(paragraph)
            nearby = paragraph[match.end():end][:120]
            password = re.search(r"(?:提取码|提取碼|密码|密碼|口令)\s*[:：]?\s*([a-zA-Z0-9]{4,8})\b", nearby)
            links.append({"url": url, "title": "", "snippet": (title + " " + paragraph).strip()[:800],
                          **({'original_url':original_url} if original_url != url else {}),
                          "password": share_password(url) or (password.group(1) if password and disk_type(url) else "")})
    return links


def extract_page(html, base_url, terms):
    parser = PageParser()
    parser.feed(html)
    text = "".join(parser.parts)
    links = []
    for index, anchor in enumerate(parser.links):
        url = urljoin(base_url, unescape(anchor["url"]))
        if urlsplit(url).scheme not in {"http", "https"}:
            continue
        context = text[max(0, anchor["offset"] - 180):anchor["offset"] + 220]
        # Relevance must come from this block, not an adjacent book/ad.
        before_block = text[:anchor["offset"]].rsplit("\n\n", 1)[-1]
        after_block = text[anchor["offset"]:].split("\n\n", 1)[0]
        local = before_block + after_block
        resource_anchor = bool(disk_type(url) or is_resource_file(url) or re.search(r"download|attachment|下载|附件", anchor["text"], re.I))
        residual = re.sub(r"(?:提取码|提取碼|密码|密碼|passcode|password|extraction code)\s*[:：]?\s*[a-zA-Z0-9]{4,8}\b", "", local, flags=re.I)
        residual = re.sub(r"baidu drive|baidu|quark|aliyun|alipan|cloud drive|google drive|onedrive|百度网盘|百度云盘|百度云|夸克网盘|阿里云盘|网盘|提取码|下载地址|资源链接|download|attachment|下载|附件|点击|链接|TXT|EPUB|PDF|\W|\d", "", residual, flags=re.I)
        title_fallback = resource_anchor and relevant(parser.title, terms) and not residual.strip()
        if not relevant(anchor["text"] + " " + local, terms) and not title_fallback:
            continue
        context = (parser.title + " " if title_fallback else "") + local

        end = parser.links[index + 1]["offset"] if index + 1 < len(parser.links) else len(text)
        after = text[anchor["offset"] + len(anchor["text"]):end].split("\n\n", 1)[0][:120]
        previous = parser.links[index - 1]["offset"] + len(parser.links[index - 1]["text"]) if index else 0
        before = text[previous:anchor["offset"]].rsplit("\n\n", 1)[-1][-120:]
        codes = re.findall(r"(?:提取码|提取碼|密码|密碼|口令)\s*[:：]?\s*([a-zA-Z0-9]{4,8})\b", after)
        previous_in_block = index > 0 and "\n\n" not in text[parser.links[index - 1]["offset"]:anchor["offset"]]
        if not codes and not previous_in_block:
            codes = re.findall(r"(?:提取码|提取碼|密码|密碼|口令)\s*[:：]?\s*([a-zA-Z0-9]{4,8})\b", before)[-1:]
        links.append({"url": url, "title": anchor["text"].strip()[:240], "snippet": context.strip()[:400],
                      "password": share_password(url) or (codes[0] if codes and disk_type(url) else ""),
                      "resource_link": resource_anchor})
    for row in resource_links(text, terms, title=parser.title):
        row["title"] = parser.title.strip() or next((t for t in terms if relevant(row["snippet"], [t])), "资源入口")
        existing = next((x for x in links if x["url"] == row["url"]), None)
        if existing:
            existing["password"] = row["password"] or existing["password"]
        else:
            links.append(row)
    thread_links = sum(bool(re.search(r"thread|viewtopic|showthread|topic|mod=viewthread", x["url"], re.I)) for x in parser.links)
    is_forum = "generator" in parser.forum_signals or "structure" in parser.forum_signals or ("form" in parser.forum_signals and thread_links > 0) or thread_links >= 2
    return {"title": parser.title.strip(), "text": text[:40000], "links": links, "is_forum": is_forum,
            "login_required": parser.has_password or bool(re.search(r"请(?:先)?登录后(?:查看|下载)|登录后可见|Sign in to continue", text, re.I))}
