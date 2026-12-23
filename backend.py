#!/usr/bin/env python3
"""Wuhiufan topic distill backend v2. Original code, visitor needs no key.
Free public sources only: YouTube via yt-dlp (search/channel/comments/subtitles),
Bilibili public search, GitHub search API, HN Algolia, FxTwitter profile.
TikTok/Reddit/Xiaohongshu/Douyin search has no no-key public API: not faked,
those go through paste-link replication.
"""
import http.cookiejar, json, math, os, re, statistics, subprocess, tempfile, threading, time, urllib.parse, urllib.request
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

YTDLP = os.environ.get("YTDLP", os.path.expanduser("~/tg-tool-bot/yt-dlp"))
PORT = int(os.environ.get("PORT", "18080"))
cache = {}
hits = defaultdict(deque)

def rate_ok(ip):
    now = time.time(); q = hits[ip]
    while q and q[0] < now - 3600: q.popleft()
    if len(q) >= 30: return False
    q.append(now); return True

def get_json(url, timeout=15, headers=None):
    h = {"User-Agent": "Mozilla/5.0 wuhiufan-topic/2.0", "Accept": "application/json"}
    if headers: h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))

def ytdlp_json(args, timeout=55):
    out = subprocess.run([YTDLP, "--js-runtimes", "node", "--no-warnings"] + args, capture_output=True, text=True, timeout=timeout)
    if not out.stdout.strip(): raise RuntimeError("yt-dlp empty")
    d = json.loads(out.stdout)
    if not isinstance(d, dict): raise RuntimeError("yt-dlp null")
    return d

def thumb(e):
    ts = e.get("thumbnails") or []
    return (ts[-1].get("url") if ts else "") or e.get("thumbnail") or ""

def yt_item(e):
    return {"platform": "YouTube", "title": e.get("title") or "",
            "url": f"https://www.youtube.com/watch?v={e['id']}",
            "metric": e.get("view_count") or 0, "metric_label": "播放",
            "author": e.get("channel") or e.get("uploader") or "",
            "duration": e.get("duration"), "thumbnail": thumb(e), "id": e["id"]}

def yt_search(query, n=12):
    d = ytdlp_json(["--flat-playlist", "-J", f"ytsearch{n}:{query}"], timeout=40)
    return [yt_item(e) for e in d.get("entries") or [] if e and e.get("id")]

def bili_search(query, n=12):
    try:
        return _bili_search(query, n)
    except Exception:
        time.sleep(1.5)
        return _bili_search(query, n)

_bili_opener = None
_bili_lock = threading.Lock()
def bili_get(url):
    global _bili_opener
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130 Safari/537.36",
               "Referer": "https://www.bilibili.com/"}
    with _bili_lock:
        if _bili_opener is None:
            cj = http.cookiejar.CookieJar()
            _bili_opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
            try: _bili_opener.open(urllib.request.Request("https://www.bilibili.com/", headers=headers), timeout=15).read(100)
            except Exception: pass
        opener = _bili_opener
    req = urllib.request.Request(url, headers=headers)
    with opener.open(req, timeout=15) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))

def _bili_search(query, n=12):
    d = bili_get("https://api.bilibili.com/x/web-interface/search/type?" + urllib.parse.urlencode(
        {"search_type": "video", "keyword": query, "page": 1, "order": "click"}))
    out = []
    for it in ((d.get("data") or {}).get("result") or [])[:n]:
        title = re.sub(r"</?em[^>]*>", "", it.get("title") or "")
        dur = it.get("duration") or ""
        secs = None
        parts = str(dur).split(":")
        if all(p.isdigit() for p in parts):
            secs = 0
            for p in parts: secs = secs * 60 + int(p)
        out.append({"platform": "B站", "title": title,
                    "url": (it.get("arcurl") or "").replace("http://", "https://"),
                    "metric": it.get("play") or 0, "metric_label": "播放",
                    "author": it.get("author") or "", "duration": secs,
                    "thumbnail": ("https:" + it["pic"]) if str(it.get("pic", "")).startswith("//") else (it.get("pic") or ""),
                    "likes": it.get("like"), "id": str(it.get("id") or "")})
    return out

def gh_search(query, n=8):
    d = get_json("https://api.github.com/search/repositories?" + urllib.parse.urlencode(
        {"q": query, "sort": "stars", "order": "desc", "per_page": n}))
    return [{"platform": "GitHub", "title": it.get("full_name", "") + " — " + (it.get("description") or "")[:90],
             "url": it.get("html_url", ""), "metric": it.get("stargazers_count") or 0,
             "metric_label": "星标", "author": (it.get("owner") or {}).get("login", ""),
             "duration": None, "thumbnail": "", "id": str(it.get("id") or "")} for it in d.get("items", [])]

def hn_search(query, n=8):
    d = get_json("https://hn.algolia.com/api/v1/search?" + urllib.parse.urlencode(
        {"query": query, "tags": "story", "hitsPerPage": n}))
    return [{"platform": "讨论区", "title": h.get("title") or "",
             "url": h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
             "metric": h.get("points") or 0, "metric_label": "热度分", "author": h.get("author") or "",
             "duration": None, "thumbnail": "", "id": str(h.get("objectID") or "")}
            for h in d.get("hits", []) if h.get("title")]

def reddit_try(community, query):
    # Public JSON is usually blocked without OAuth; try once, report honestly.
    sub = re.sub(r"[^A-Za-z0-9_]", "", community or "")
    url = (f"https://www.reddit.com/r/{sub}/search.json?" if sub else "https://www.reddit.com/search.json?")
    url += urllib.parse.urlencode({"q": query, "sort": "top", "limit": 10, "restrict_sr": 1 if sub else 0})
    d = get_json(url, timeout=12)
    out = []
    for c in ((d.get("data") or {}).get("children") or []):
        p = c.get("data") or {}
        out.append({"platform": "Reddit", "title": p.get("title") or "",
                    "url": "https://www.reddit.com" + (p.get("permalink") or ""),
                    "metric": p.get("score") or 0, "metric_label": "赞", "author": p.get("author") or "",
                    "duration": None, "thumbnail": "", "id": p.get("id") or ""})
    return out

def x_profile(handle):
    h = re.sub(r"[^A-Za-z0-9_]", "", (handle or "").lstrip("@"))
    if not h: return None
    d = get_json(f"https://api.fxtwitter.com/{h}", timeout=12)
    u = d.get("user") or {}
    if not u: return None
    return {"platform": "X", "title": f"@{u.get('screen_name')} {u.get('name','')} — {(u.get('description') or '')[:90]}",
            "url": u.get("url") or f"https://x.com/{h}", "metric": u.get("followers") or 0,
            "metric_label": "粉丝", "author": u.get("name") or "", "duration": None,
            "thumbnail": u.get("avatar_url") or "", "id": h}

def benchmark_channel(bench, niche):
    """Channel distillation: recent videos, duration groups, median views."""
    bench = (bench or "").strip()
    if not bench: return None
    m = re.search(r"(?:youtube\.com/)?(@[A-Za-z0-9_.\-]+)", bench)
    items, mode = [], ""
    if m or bench.startswith("http"):
        url = bench if bench.startswith("http") else f"https://www.youtube.com/{m.group(1)}/videos"
        if "/videos" not in url and "@" in url: url = url.rstrip("/") + "/videos"
        d = ytdlp_json(["--flat-playlist", "--playlist-end", "30", "-J", url], timeout=55)
        items = [yt_item(e) for e in d.get("entries") or [] if e and e.get("id")]
        mode = "频道最近视频"
    else:
        items = yt_search(f"{bench} {niche}".strip(), 20)
        mode = "按频道名+赛道补搜（非频道主页直取）"
    if not items: return {"name": bench, "mode": mode, "videos": [], "groups": [], "median": None, "formula": ""}
    views = [i["metric"] for i in items if i["metric"]]
    groups = []
    for label, lo, hi in [("短片 <1分钟", 0, 60), ("中片 1-10分钟", 60, 600), ("长片 >10分钟", 600, 10**9)]:
        g = [i for i in items if i.get("duration") is not None and lo <= i["duration"] < hi]
        if g:
            gv = [i["metric"] for i in g if i["metric"]]
            groups.append({"label": label, "count": len(g),
                           "median": int(statistics.median(gv)) if gv else None,
                           "top": max(g, key=lambda x: x["metric"])["title"]})
    top = sorted(items, key=lambda x: -x["metric"])[:5]
    best_group = max(groups, key=lambda g: g["median"] or 0) if groups else None
    formula = ""
    if best_group:
        formula = f"常态看中位数不看爆款：{best_group['label']} 中位播放 {best_group['median']:,}，是这个对标最稳的一档；先按这一档的时长和标题句式做。"
    return {"name": bench, "mode": mode, "videos": top, "all_count": len(items),
            "median": int(statistics.median(views)) if views else None,
            "groups": groups, "formula": formula}

COMMENT_CLASSES = [
    ("提问", r"\?|？|how|why|what|怎么|为什么|如何|能不能|请问"),
    ("抱怨", r"hate|worst|broken|doesn'?t work|难用|坑|翻车|失望|太贵|没用"),
    ("求推荐", r"recommend|which|best|推荐|哪个好|求|有没有"),
    ("想要更多", r"more|part 2|tutorial|please make|多出|续集|教程|下一期|详细"),
]

def yt_comments(video):
    d = ytdlp_json(["--skip-download", "--write-comments",
                    "--extractor-args", "youtube:comment_sort=top;max_comments=20,all,20",
                    "-J", video["url"]], timeout=35)
    cs = [c for c in d.get("comments") or [] if c.get("parent") == "root" and c.get("text")]
    cs.sort(key=lambda c: -(c.get("like_count") or 0))
    out = []
    for c in cs[:12]:
        cls = next((label for label, pat in COMMENT_CLASSES if re.search(pat, c["text"], re.I)), "其他")
        out.append({"text": c["text"][:220], "likes": c.get("like_count") or 0,
                    "author": c.get("author") or "", "class": cls,
                    "video_title": video["title"], "video_url": video["url"]})
    return out

def bili_comments(video):
    aid = video.get("id")
    if not aid: return []
    d = bili_get(f"https://api.bilibili.com/x/v2/reply/main?oid={aid}&type=1&mode=3&ps=20")
    out = []
    for x in ((d.get("data") or {}).get("replies") or []):
        text = ((x.get("content") or {}).get("message") or "").strip()
        if not text: continue
        cls = next((label for label, pat in COMMENT_CLASSES if re.search(pat, text, re.I)), "其他")
        out.append({"text": text[:220], "likes": x.get("like") or 0,
                    "author": (x.get("member") or {}).get("uname") or "", "class": cls,
                    "video_title": video["title"], "video_url": video["url"]})
    out.sort(key=lambda c: -c["likes"])
    return out[:12]

def yt_subtitle_opening(video):
    with tempfile.TemporaryDirectory() as td:
        out = subprocess.run([YTDLP, "--js-runtimes", "node", "--no-warnings", "--skip-download", "--write-auto-subs",
                              "--write-subs", "--sub-langs", "zh.*,en.*", "--sub-format", "vtt",
                              "-o", os.path.join(td, "s.%(ext)s"), video["url"]],
                             capture_output=True, text=True, timeout=28)
        texts = []
        for f in sorted(os.listdir(td)):
            raw = open(os.path.join(td, f), encoding="utf-8", errors="ignore").read()
            lines = []
            for ln in raw.splitlines():
                ln = re.sub(r"<[^>]+>", "", ln).strip()
                if ln and "-->" not in ln and not ln.isdigit() and ln != "WEBVTT" and not ln.startswith(("Kind:", "Language:")):
                    if not lines or lines[-1] != ln: lines.append(ln)
            if lines: texts.append(" ".join(lines))
        if not texts: return None
        opening = texts[0][:360]
        kind = "结论先行"
        if re.search(r"\?|？", opening[:120]): kind = "提问开场"
        elif re.search(r"but|however|但是|却|没想到", opening[:160], re.I): kind = "冲突/反转开场"
        elif re.search(r"today|in this video|这期|今天", opening[:120], re.I): kind = "预告开场"
        return {"video_title": video["title"], "video_url": video["url"],
                "opening": opening, "opening_type": kind}

PATTERNS = [
    ("新手入门", r"beginner|入门|新手|零基础|for beginners", "新手别乱学：{niche}只先走完这条最短路线"),
    ("收敛清单", r"only|best|top|必备|只留|tools you need", "别装一堆：{niche}最后只留这几个"),
    ("限时速成", r"minute|分钟|in \d+|快速|速成", "给{niche}留一顿饭时间：从零跑通第一遍"),
    ("避坑纠错", r"mistake|wrong|avoid|坑|别|不要|99%", "做{niche}最容易白忙的几处，先避开再动手"),
    ("免费平替", r"free|免费|open.?source|开源", "{niche}不用先付费：免费路子先跑通再说"),
    ("实测对比", r"vs|versus|compare|对比|实测|tested", "同题实测{niche}：差距不在工具，在用法"),
    ("完整教程", r"full course|complete|guide|教程|全套|masterclass", "{niche}完整走一遍：每一步都留截图和清单"),
]
FORMATS = ["短视频", "长文", "图文", "串帖/短帖", "长视频", "图文", "短视频"]

def score(item):
    return round(min(98, 42 + math.log10(max(1, item["metric"])) * 9), 1)

def collect(body):
    niche = str(body.get("niche", "")).strip()[:80]
    keywords = [k.strip()[:60] for k in (body.get("keywords") or []) if str(k).strip()][:3]
    if not keywords: keywords = [niche]
    platforms = body.get("platforms") or ["youtube", "bilibili", "github", "hn"]
    bench = str(body.get("benchmark", "")).strip()[:80]
    reddit_community = str(body.get("reddit_community", "")).strip()[:40]
    x_account = str(body.get("x_account", "")).strip()[:40]
    want_comments = body.get("comments", True)
    want_subs = body.get("subtitles", True)
    jobs, errors = {}, []
    def add(name, fn): jobs[name] = fn
    for kw in keywords:
        if "youtube" in platforms: add(f"YouTube「{kw}」", lambda kw=kw: yt_search(kw, 12))
        if "bilibili" in platforms: add(f"B站「{kw}」", lambda kw=kw: bili_search(kw, 12))
        if "github" in platforms: add(f"GitHub「{kw}」", lambda kw=kw: gh_search(kw, 6))
        if "hn" in platforms: add(f"讨论区「{kw}」", lambda kw=kw: hn_search(kw, 6))
    if "reddit" in platforms or reddit_community:
        add("Reddit", lambda: reddit_try(reddit_community, keywords[0]))
    if x_account:
        add("X对标账号", lambda: [p for p in [x_profile(x_account)] if p])
    sources = []
    bench_future = None
    bench_ex = ThreadPoolExecutor(max_workers=1)
    if bench:
        bench_future = bench_ex.submit(benchmark_channel, bench, niche)
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(fn): name for name, fn in jobs.items()}
        for fut in as_completed(futs):
            name = futs[fut]
            try: sources += [s for s in fut.result() if s]
            except Exception as e:
                hint = "（无免 Key 公开接口被拦，已跳过；粘链接可复刻）" if name == "Reddit" else ""
                errors.append(f"{name} 本轮没取到{hint}")
    seen, uniq = set(), []
    for s in sorted(sources, key=lambda x: -x["metric"]):
        k = (s["platform"], s["title"].lower()[:60])
        if k in seen or not s["title"]: continue
        seen.add(k); uniq.append(s)
    sources = uniq[:60]
    if not sources:
        return {"ok": False, "error": "这轮免费源都没取到数据，换个关键词再试。", "errors": errors}
    bench_data = None
    if bench_future is not None:
        try: bench_data = bench_future.result(timeout=45)
        except Exception: errors.append("对标频道本轮没取到，已跳过")
    bench_ex.shutdown(wait=False)
    yt_top = [s for s in sources if s["platform"] == "YouTube"][:3]
    comments, openings = [], []
    tasks = {}
    with ThreadPoolExecutor(max_workers=5) as ex:
        if want_comments:
            for v in yt_top: tasks[ex.submit(yt_comments, v)] = ("comments", v)
            for v in [s for s in sources if s["platform"] == "B站"][:3]:
                tasks[ex.submit(bili_comments, v)] = ("comments", v)
        if want_subs:
            for v in yt_top[:2]: tasks[ex.submit(yt_subtitle_opening, v)] = ("subs", v)
        for fut in as_completed(tasks):
            kind, v = tasks[fut]
            try:
                r = fut.result()
                if kind == "comments": comments += r
                elif r: openings.append(r)
            except Exception:
                errors.append(f"{'热评' if kind=='comments' else '字幕'}「{v['title'][:24]}」没取到，已跳过")
    comments.sort(key=lambda c: -c["likes"])
    by_class = {}
    for c in comments: by_class.setdefault(c["class"], []).append(c)
    comment_summary = [{"class": k, "count": len(v), "top": v[:2]} for k, v in
                       sorted(by_class.items(), key=lambda kv: -len(kv[1]))]
    pattern_counts = []
    for label, pat, _ in PATTERNS:
        n = sum(1 for s in sources if re.search(pat, s["title"], re.I))
        if n: pattern_counts.append({"pattern": label, "count": n})
    pattern_counts.sort(key=lambda x: -x["count"])
    by_platform = {}
    for s in sources: by_platform.setdefault(s["platform"], []).append(s)
    return {"ok": True, "niche": niche, "keywords": keywords, "sources": sources,
            "by_platform": {k: len(v) for k, v in by_platform.items()},
            "benchmark": bench_data, "comments": comments[:24],
            "comment_summary": comment_summary, "openings": openings,
            "pattern_counts": pattern_counts, "errors": errors,
            "calls_estimate": len(jobs) + (3 if want_comments else 0) + (2 if want_subs else 0),
            "cost": "¥0（免费公开源，不用填 Key）", "generated_at": int(time.time())}

def make_topics(data, positioning, count):
    niche = data.get("niche") or "这个赛道"
    sources = data.get("sources") or []
    comments = data.get("comments") or []
    topics, used = [], set()
    for idx, (label, pat, tpl) in enumerate(PATTERNS):
        hit = next((s for s in sources if re.search(pat, s["title"], re.I) and s["url"] not in used), None)
        if not hit: continue
        used.add(hit["url"])
        sc = score(hit)
        topics.append({"title": tpl.format(niche=niche), "pattern": label, "score": sc,
                       "scores": {"热度": sc, "差异化": round(min(95, sc - 4 + idx * 2), 1),
                                  "可做性": round(min(96, 88 - idx * 3), 1)},
                       "format": FORMATS[idx % len(FORMATS)],
                       "basis": f"依据：{hit['platform']}「{hit['title'][:48]}」{hit['metric_label']} {hit['metric']:,}，标题命中「{label}」结构。",
                       "hook": f"开头先给结果，再拆「{label}」这条结构为什么有人看完。",
                       "angle": (positioning or "给刚入门的人") + "，只讲一个能当天跑通的小结果。",
                       "evidence": hit,
                       "outline": ["结果先行：一句话说清做完得到什么", "照着做：3-5 步，每步留证据",
                                   "翻车点：最容易卡住的一处和解法", "清单收尾：可收藏的一页纸"],
                       "pitfall": "别把对标标题换个词就发；换场景、换实测、换清单。"})
    # Comment-driven topics: real audience demand
    for c in comments:
        if len(topics) >= count: break
        if c["class"] not in ("提问", "求推荐", "想要更多") or c["video_url"] in used: continue
        used.add(c["video_url"])
        ev = next((s for s in sources if s["url"] == c["video_url"]), sources[0] if sources else None)
        if not ev: continue
        topics.append({"title": f"评论区都在问的{niche}问题，我实测一遍给你答案", "pattern": "评论需求",
                       "score": round(min(94, score(ev) - 2), 1),
                       "scores": {"热度": round(score(ev) - 2, 1), "差异化": 90.0, "可做性": 92.0},
                       "format": "短视频",
                       "basis": f"依据：热评（{c['likes']} 赞，{c['class']}）「{c['text'][:60]}」",
                       "hook": "先念出评论区原话，再当场实测回答。",
                       "angle": (positioning or "给刚入门的人") + "，用观众自己的问题当选题。",
                       "evidence": ev,
                       "outline": ["亮出热评原话", "实测过程", "结论和适用边界", "置顶评论补链接"],
                       "pitfall": "只引用问题不实测，等于蹭评论；必须给出自己的结果。"})
    i = 0
    while len(topics) < count and i < len(sources):
        s = sources[i]; i += 1
        if s["url"] in used: continue
        used.add(s["url"])
        topics.append({"title": f"拆「{s['title'][:22]}」的结构，用自己的实测重做一遍", "pattern": "结构拆解",
                       "score": score(s),
                       "scores": {"热度": score(s), "差异化": 84.0, "可做性": 86.0},
                       "format": "图文",
                       "basis": f"依据：{s['platform']}「{s['title'][:48]}」{s['metric_label']} {s['metric']:,}。",
                       "hook": "先放原帖数据，再说我复刻时改了哪三处。",
                       "angle": (positioning or "给刚入门的人") + "，重点在可复现，不在围观。",
                       "evidence": s,
                       "outline": ["原帖为什么爆：标题/开头/节奏", "我的版本改了什么", "实测过程与结果", "能直接抄走的模板"],
                       "pitfall": "只拆不做会变成搬运；必须有自己的过程和结果。"})
    topics.sort(key=lambda t: -t["score"])
    top = sources[0] if sources else None
    summary = ""
    if top:
        summary = (f"本轮取到 {len(sources)} 条真实信号（{data.get('by_platform')}），最高一条在{top['platform']}，"
                   f"{top['metric_label']} {top['metric']:,}。热评 {len(comments)} 条已按提问/抱怨/求推荐/想要更多归类；"
                   f"评分按真实热度折算，是编辑评估不是平台数据。")
    return {"ok": True, "niche": niche, "summary": summary, "topics": topics[:count],
            "generated_at": int(time.time())}

def replicate(text):
    m = re.search(r"https?://[^\s\"'<>]+", text or "")
    if not m: return {"ok": False, "error": "没识别到链接，把视频链接或整段分享文案粘进来。"}
    url = m.group(0).rstrip("，。)")
    try:
        d = ytdlp_json(["--skip-download", "-J", url], timeout=55)
    except Exception:
        return {"ok": False, "error": "这个链接没取到公开信息。小红书、视频号用手机端复制链接；抖音手机/电脑端都可以，再试一次。"}
    src = {"title": d.get("title") or "", "url": d.get("webpage_url") or url,
           "platform": d.get("extractor_key") or "", "views": d.get("view_count"),
           "likes": d.get("like_count"), "comments": d.get("comment_count"),
           "duration": d.get("duration"), "author": d.get("uploader") or d.get("channel") or "",
           "description": (d.get("description") or "")[:500], "tags": (d.get("tags") or [])[:10],
           "thumbnail": d.get("thumbnail") or ""}
    opening = None
    if "youtube" in url or "youtu.be" in url:
        try: opening = yt_subtitle_opening({"title": src["title"], "url": src["url"]})
        except Exception: opening = None
    dur = src["duration"] or 60
    try: dur = float(dur)
    except Exception: dur = 60
    hook_type = "结果先行"
    if re.search(r"\?|？", src["title"]): hook_type = "提问钩子"
    elif re.search(r"\d", src["title"]): hook_type = "数字钩子"
    elif re.search(r"别|不要|坑|mistake|wrong", src["title"], re.I): hook_type = "避坑钩子"
    plan = [f"钩子类型：{hook_type}。前 3 秒先给结果或冲突，不自我介绍",
            "结构：问题→演示→反转/结果→清单收尾",
            "换成自己的：换场景、换实测数据、换例子，标题只借结构不借原句",
            "结尾留一个可收藏的清单或模板，评论区置顶补充"]
    timed = [{"at": "0-3秒", "do": "钩子：结果/冲突先行"},
             {"at": f"3-{max(10, int(dur*0.6))}秒", "do": "演示核心步骤，每步留画面证据"},
             {"at": f"{max(10, int(dur*0.6))}-{int(dur)}秒", "do": "结果+清单收尾，引导收藏"}]
    title_variants = [src["title"][:40] + "（换场景版）",
                      "我照着爆款结构实测了一遍，结果和想的不一样",
                      "新手照抄这条结构：先做对一件事"]
    return {"ok": True, "source": src, "opening": opening, "plan": plan,
            "timed_outline": timed, "title_variants": title_variants,
            "cover_text": (src["title"][:14] or "照着做")}

class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def send_json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_OPTIONS(self): self.send_json({})
    def do_GET(self):
        if self.path.startswith("/health"): self.send_json({"ok": True, "service": "wuhiufan-topic", "version": 2})
        else: self.send_json({"ok": False, "error": "not found"}, 404)
    def do_POST(self):
        ip = self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")[0].strip()
        if not rate_ok(ip): return self.send_json({"ok": False, "error": "请求太密了，一小时后再试。"}, 429)
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        except Exception:
            return self.send_json({"ok": False, "error": "请求格式不对。"}, 400)
        try:
            if self.path.startswith("/api/collect"):
                if not str(body.get("niche", "")).strip():
                    return self.send_json({"ok": False, "error": "先填赛道关键词。"}, 400)
                key = "collect:" + json.dumps(body, sort_keys=True, ensure_ascii=False)
                if key in cache and cache[key][0] > time.time() - 1800:
                    return self.send_json(cache[key][1])
                r = collect(body)
                if r.get("ok"): cache[key] = (time.time(), r)
                self.send_json(r)
            elif self.path.startswith("/api/topics"):
                data = body.get("collect") or {}
                if not data.get("sources"):
                    return self.send_json({"ok": False, "error": "先点开始搜集，拿到数据再出选题。"}, 400)
                self.send_json(make_topics(data, str(body.get("positioning", "")).strip()[:80],
                                           max(3, min(12, int(body.get("count", 10))))))
            elif self.path.startswith("/api/distill"):
                if not str(body.get("niche", "")).strip():
                    return self.send_json({"ok": False, "error": "先填赛道关键词。"}, 400)
                data = collect(body)
                if not data.get("ok"): return self.send_json(data)
                r = make_topics(data, str(body.get("positioning", "")).strip()[:80],
                                max(3, min(12, int(body.get("count", 10)))))
                r.update({"sources": data["sources"][:15], "comments": data["comments"],
                          "benchmark": data["benchmark"], "errors": data["errors"]})
                self.send_json(r)
            elif self.path.startswith("/api/replicate"):
                self.send_json(replicate(str(body.get("text", ""))[:2000]))
            else:
                self.send_json({"ok": False, "error": "not found"}, 404)
        except subprocess.TimeoutExpired:
            self.send_json({"ok": False, "error": "数据源这轮超时，稍后再试一次。"}, 504)
        except Exception as e:
            import traceback; traceback.print_exc()
            self.send_json({"ok": False, "error": f"后端出错：{type(e).__name__}，稍后再试一次。"}, 500)

if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
