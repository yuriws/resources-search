"""Public index targets; these are not native or authenticated platform searches."""
from urllib.parse import urlsplit


SOCIAL_PLATFORMS = {
    "weibo": {"label": "微博", "domains": ("weibo.com", "weibo.cn")},
    "x": {"label": "X / Twitter", "domains": ("x.com", "twitter.com")},
    "bilibili": {"label": "B站", "domains": ("bilibili.com",)},
    "zhihu": {"label": "知乎", "domains": ("zhihu.com",)},
    "xiaohongshu": {"label": "小红书", "domains": ("xiaohongshu.com",)},
    "douban": {"label": "豆瓣", "domains": ("douban.com",)},
}


def platform_for_url(url):
    try:
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    return next((key for key, platform in SOCIAL_PLATFORMS.items()
                 if any(host == domain or host.endswith("." + domain) for domain in platform["domains"])), "")
