"""Explainable ranking of clues; none of these signals verify file contents."""
import re
from urllib.parse import urlsplit

from .parsing import relevant, resource_links
from .social import platform_for_url


def assess_candidate(row, task):
    if task.get('kind') == 'manga':
        from .manga import assess_manga
        result=assess_manga(row,task)
        result['source_platform']=platform_for_url(row['url'])
        return result
    title, snippet = row.get("title", ""), row.get("snippet", "")
    text = title + " " + snippet
    parts = urlsplit(row["url"])
    terms = [task["query"], *task.get("aliases", [])]
    score = 4 if relevant(title, terms) else 1
    reasons = ["标题匹配" if relevant(title, terms) else "摘要匹配"]
    formats = list(dict.fromkeys(x.upper() for x in re.findall(r"(?<![a-z0-9])(?:txt|epub|pdf|mobi|azw3|zip)(?![a-z0-9])", text + " " + parts.path, re.I)))
    if formats:
        score += 3
        reasons.append("格式线索：" + " / ".join(formats))
    if task.get("author") and relevant(text, [task["author"]]):
        score += 3
        reasons.append("作者匹配" if task["kind"] == "novel" else "讲师匹配")
    if row["kind"] in {"share", "file"}:
        score += 3
        reasons.append("已提取资源入口，内容待核实")
    platform = platform_for_url(row["url"])
    platform_video = platform == "bilibili" and parts.path.startswith("/video/")
    adaptation = bool(re.search(r"短剧|漫剧|电视剧|电影在线观看|全集免费观看|全集高清|第\d+集|动画|动漫|有声|听书|广播剧|\b(?:mp4|mkv)\b", text, re.I))
    ebook_signal = bool(set(formats) & {"TXT", "EPUB", "PDF", "MOBI", "AZW3"} or re.search(r"电子书|小说文本|原著文本|文字版", text))
    access_signal = bool(re.search(r"下载|网盘|提取码|分享|附件|download|attachment", text, re.I))
    linked_resource = bool(resource_links(snippet, terms, title=title)) if platform_video else False
    # Mentioning an adaptation's original book is not evidence of book access.
    offer_text = re.sub(r"(?:根据[^，。；\n（）()]{0,40}改编|改编自[^，。；\n（）()]{0,40})", "", title + "\n" + snippet)
    book = r"(?:电子书|原著(?:小说|文本)?|小说文本|文字版|(?<![a-z0-9])(?:txt|epub|pdf|mobi|azw3)(?![a-z0-9]))"
    access = r"(?:下载|网盘|提取码|分享|附件|download|attachment)"
    nearby = r"[^，。；\n]{0,24}"
    contextual_offer = bool(re.search(book + nearby + access + "|" + access + nearby + book, offer_text, re.I))
    # Search snippets often separate an explicit ebook title from its drive URL.
    split_offer = bool(re.search(book, offer_text.split("\n", 1)[0], re.I) and linked_resource
                       and not re.search(r"\b(?:mp4|mkv)\b", offer_text, re.I))
    book_resource = (contextual_offer or split_offer) if adaptation else (ebook_signal and access_signal or linked_resource)
    video = task["kind"] == "novel" and not book_resource and bool(adaptation or parts.hostname in {"www.iqiyi.com", "v.qq.com", "www.youku.com"} or platform_video)
    if task["kind"] == "novel" and platform_video and book_resource:
        reasons.append("含电子书或资源入口线索，保留跟进；内容待核实")
    promo = bool(re.search(r"鸿蒙|双端适配|解锁版|安卓.*IOS|智能分身", title, re.I))
    if video:
        score -= 12
        reasons.append("同名影视线索，小说匹配度低")
    if promo:
        score -= 6
        reasons.append("下载宣传词较多，需优先核实")
    source_type = "share" if row["kind"] == "share" else "file" if row["kind"] == "file" else "channel" if parts.hostname in {"t.me", "telegram.me"} else "social" if platform else "forum" if row.get("forum_evidence") or parts.hostname == "tieba.baidu.com" or re.search(r"(?:bbs|forum|thread|viewthread|topic)(?:[./_?=-]|$)", row["url"], re.I) else "page"
    # Following is about likely resource utility, separate from title/author match.
    utility = 0
    if row["kind"] in {"share", "file"}:
        utility += 15
    if re.search(r"attachment|download|附件|下载|网盘|提取码", text + " " + parts.path, re.I):
        utility += 10
    if formats:
        utility += 3
    if source_type == "forum":
        utility += 4
    if re.search(r"wikipedia|baike|encyclopedia", row["url"] + " " + text, re.I):
        utility -= 14
    if re.search(r"buy|paperback|hardcover|price|购物车|购买|售价|京东|当当", text, re.I):
        utility -= 16
    if re.search(r"在线阅读|章节目录|上一章|下一章|chapter|read online", text, re.I):
        utility -= 8
    if video or promo:
        utility -= 20
    return {"follow_priority": utility, "score": score, "match_level": "low" if video or promo else "related", "match_reasons": reasons,
            "media_type": "video" if video or platform_video else "document" if formats else "unknown", "formats": formats, "source_type": source_type, "source_platform": platform}
