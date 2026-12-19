#!/usr/bin/env python3
import datetime, html, json, os, re, urllib.parse, urllib.request, xml.etree.ElementTree as ET

ARCHIVE_PATH = "articles.json"
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
USER_AGENT = "KomorebiPressBot/1.0"

RSS_FEEDS = [
    ("BBC News", "bbc", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("NPR News", "npr", "https://feeds.npr.org/1001/rss.xml"),
    ("Al Jazeera", "aljazeera", "https://www.aljazeera.com/xml/rss/all.xml"),
    ("The New York Times", "nyt", "https://rss.nytimes.com/services/xml/rss/nyt/HomePage.xml"),
    ("The Atlantic", "atlantic", "https://www.theatlantic.com/feed/all/"),
    ("The Economist", "economist", "https://www.economist.com/international/rss.xml"),
]

def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")

def infer_topics(text):
    t = (text or "").lower()
    topics = []
    if re.search(r"econom|market|inflation|bank|trade|gdp|business|tariff|wage|cost|financ|oil", t): topics.append("economy")
    if re.search(r"politic|elect|senate|congress|president|minister|government|parliament|policy|war", t): topics.append("politics")
    if re.search(r"climate|carbon|forest|emission|energy|warming|solar|green|environment|nature", t): topics.append("environment")
    if re.search(r"\bai\b|tech|chip|datacenter|software|cyber|robot|space|science|digital", t): topics.append("tech")
    if not topics or re.search(r"communit|health|school|worker|housing|people|public|culture", t): topics.append("society")
    return list(dict.fromkeys(topics))[:2]

def clean_html(raw):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw or ""))).strip()

def extract_full_text(url):
    try:
        raw = http_get(f"https://r.jina.ai/{url}", timeout=25)
        idx = raw.find("Markdown Content:")
        body = raw[idx + len("Markdown Content:"):] if idx >= 0 else raw
        paras, seen = [], set()
        for b in re.split(r"\n\s*\n", body):
            b = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", b)
            b = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", b)
            b = re.sub(r"^#+\s*", "", b, flags=re.M)
            b = re.sub(r"\s+", " ", re.sub(r"\*\*|__|`" , "", b)).strip()
            if len(b) < 75 or re.match(r"^(skip to|sign in|subscribe|cookie|privacy|advertisement|follow us|related|most viewed|share|newsletter)", b, re.I):
                continue
            k = b[:60].lower()
            if k not in seen:
                seen.add(k)
                paras.append(b)
                if len(paras) >= 24: break
        return paras
    except Exception:
        return []

def translate_vi(text):
    clean = (text or "").strip()
    if not clean: return "", "auto"
    if GEMINI_API_KEY:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={urllib.parse.quote(GEMINI_API_KEY)}"
            payload = json.dumps({"contents": [{"parts": [{"text": "Hãy dịch đoạn báo tiếng Anh sau sang tiếng Việt với văn phong báo chí tự nhiên, sát nghĩa theo ngữ cảnh (không dịch word-by-word). Chỉ trả về bản dịch tiếng Việt:\n\n" + clean}]}]}).encode("utf-8")
            req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=25) as resp:
                out = json.loads(resp.read().decode("utf-8"))["candidates"][0]["content"]["parts"][0]["text"].strip()
                if out: return out, "ai"
        except Exception:
            pass
    try:
        raw = http_get(f"https://translate.googleapis.com/translate_a/single?client=gtx&sl=en&tl=vi&dt=t&q={urllib.parse.quote(clean)}", timeout=20)
        joined = "".join(seg[0] for seg in json.loads(raw)[0] if seg and seg[0]).strip()
        if joined: return joined, "auto"
    except Exception:
        pass
    return clean, "auto"

def fetch_guardian(existing_urls):
    out = []
    try:
        data = json.loads(http_get("https://content.guardianapis.com/search?api-key=test&order-by=newest&page-size=3&show-fields=headline,trailText,bodyText"))
        for item in data.get("response", {}).get("results", []):
            url = item.get("webUrl", "")
            if not url or url in existing_urls: continue
            fields = item.get("fields", {})
            body = clean_html(fields.get("bodyText", ""))
            paras, buf = [], ""
            for s in (re.findall(r"[^.!?]+[.!?]+", body) or [body]):
                buf = (buf + " " + s.strip()).strip()
                if len(buf) >= 260:
                    paras.append(buf); buf = ""
                    if len(paras) >= 24: break
            if buf and len(paras) < 24: paras.append(buf)
            out.append({"source": "The Guardian", "sourceKey": "guardian", "date": (item.get("webPublicationDate") or datetime.date.today().isoformat())[:10], "url": url, "titleEn": fields.get("headline") or item.get("webTitle", ""), "enParas": paras})
    except Exception:
        pass
    return out

def fetch_rss_outlets(existing_urls):
    out = []
    for source_name, source_key, rss_url in RSS_FEEDS:
        try:
            root = ET.fromstring(http_get(rss_url, timeout=20))
            for it in root.findall(".//item")[:2]:
                link, title, desc = (it.findtext("link") or "").strip(), clean_html(it.findtext("title") or ""), clean_html(it.findtext("description") or "")
                if not link or not title or link in existing_urls: continue
                full_paras = extract_full_text(link)
                en_paras = full_paras if len(full_paras) >= 3 else ([desc] if desc else [])
                if en_paras:
                    out.append({"source": source_name, "sourceKey": source_key, "date": datetime.date.today().isoformat(), "url": link, "titleEn": title, "enParas": en_paras})
        except Exception:
            continue
    return out

def main():
    archive = json.load(open(ARCHIVE_PATH, encoding="utf-8")) if os.path.exists(ARCHIVE_PATH) else []
    if not isinstance(archive, list): archive = []
    existing_urls = {a.get("url") for a in archive if isinstance(a, dict)}
    new_articles = []
    for c in (fetch_guardian(existing_urls) + fetch_rss_outlets(existing_urls))[:8]:
        title_vi, mode = translate_vi(c["titleEn"])
        pairs = []
        for p in c["enParas"]:
            vi_p, p_mode = translate_vi(p)
            if p_mode == "ai": mode = "ai"
            pairs.append({"en": p, "vi": vi_p})
        if not pairs: continue
        slug = re.sub(r"[^a-zA-Z0-9]", "", c["url"])[-14:]
        new_articles.append({"id": f"bot-{c['sourceKey']}-{slug}", "source": c["source"], "sourceKey": c["sourceKey"], "topics": infer_topics(c["titleEn"] + " " + c["enParas"][0]), "date": c["date"], "readTime": f"{max(2, len(pairs)//2)} phút đọc" + (" · Toàn văn" if len(pairs) >= 5 else ""), "featured": False, "isFullText": len(pairs) >= 5, "translationType": mode, "url": c["url"], "titleEn": c["titleEn"], "titleVi": title_vi, "summaryVi": (pairs[0]["vi"][:160] + "..."), "paragraphs": pairs, "vocab": []})
    if new_articles:
        archive = new_articles + archive
        json.dump(archive, open(ARCHIVE_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print(f"Added {len(new_articles)} new articles. Total: {len(archive)}.")

if __name__ == "__main__":
    main()
