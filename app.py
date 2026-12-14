import os
import re
import sqlite3
from datetime import date, datetime
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup
from flask import Flask, render_template_string, request

app = Flask(__name__)

# ==========================================
# 1. API 與外部串流連結設定
# ==========================================
TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "23006828f109f93ed556370cca07abe7")
# 留空則自動透過搜尋引擎找最新可用劇迷網址（避免單一網域遭封鎖）；亦可於 Render 環境變數設定 GIMY_DOMAIN
GIMY_DOMAIN = os.environ.get("GIMY_DOMAIN", "").strip().rstrip("/")

TMDB_BASE = "https://api.themoviedb.org/3"
IMG_BASE = "https://image.tmdb.org/t/p/w500"
BACKDROP_BASE = "https://image.tmdb.org/t/p/original"
DB_PATH = "movies.db"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-TW,zh;q=0.9,en-US;q=0.8,en;q=0.7",
}

# 台灣繁體中文電影類型對照表
ZH_TW_GENRE_MAP = {
    28: "動作",
    12: "冒險",
    16: "動畫",
    35: "喜劇",
    80: "犯罪",
    99: "紀錄",
    18: "劇情",
    10751: "家庭",
    14: "奇幻",
    36: "歷史",
    27: "恐怖",
    10402: "音樂",
    9648: "懸疑",
    10749: "愛情",
    878: "科幻",
    10770: "電視電影",
    53: "驚悚",
    10752: "戰爭",
    37: "西部",
}


# ==========================================
# 2. SQLite 資料庫初始化與快取功能
# ==========================================
def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS search_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            query TEXT NOT NULL,
            searched_at TEXT NOT NULL
        )
        """
    )
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS review_cache (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            movie_title TEXT NOT NULL,
            source TEXT NOT NULL,
            title TEXT NOT NULL,
            snippet TEXT,
            url TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()


def save_search_history(query: str):
    if not query or not query.strip():
        return
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("DELETE FROM search_history WHERE query = ?", (query.strip(),))
    c.execute(
        "INSERT INTO search_history (query, searched_at) VALUES (?, ?)",
        (query.strip(), datetime.now().strftime("%Y-%m-%d %H:%M")),
    )
    conn.commit()
    conn.close()


def get_recent_searches(limit: int = 8):
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute("SELECT query FROM search_history ORDER BY id DESC LIMIT ?", (limit,))
    rows = [r[0] for r in c.fetchall()]
    conn.close()
    return rows


# ==========================================
# 3. 台灣電影網站爬蟲模組（開眼 / 電影神搜 / 雀雀看電影）
# ==========================================
def crawl_atmovies_now_playing():
    """爬取開眼電影網台灣院線現正熱映片單；若海外機房 IP 被擋則自動切換台灣院線備援片單"""
    urls = [
        "https://www.atmovies.com.tw/movie/now/",
        "http://www.atmovies.com.tw/movie/now/",
    ]
    ignore_words = {"時刻表", "預告片", "劇照", "更多", "首頁", "排行", "本週新片", "即將上映", "二輪電影"}
    titles = []

    for url in urls:
        try:
            req_headers = dict(HEADERS)
            req_headers["Referer"] = "https://www.atmovies.com.tw/"
            resp = requests.get(url, headers=req_headers, timeout=6)
            resp.encoding = "utf-8"
            if resp.status_code != 200:
                continue
            soup = BeautifulSoup(resp.text, "html.parser")
            for a in soup.select("ul.filmListAll li a, .filmtitle a, a[href*='/movie/f']"):
                name = re.sub(r"\s+", " ", a.get_text(strip=True))
                if (
                    name
                    and 2 <= len(name) <= 30
                    and name not in ignore_words
                    and not name.isascii()
                    and name not in titles
                ):
                    titles.append(name)
                if len(titles) >= 24:
                    break
            if titles:
                return titles, "開眼電影網（@movies）即時爬蟲"
        except Exception:
            continue

    fallback_raw = tmdb_get("/movie/now_playing", {"region": "TW", "page": 1}).get("results", [])
    today_str = date.today().isoformat()
    for m in fallback_raw:
        rel_date = m.get("release_date", "")
        title = (m.get("title") or "").strip()
        if title and rel_date and rel_date <= today_str and title not in titles:
            titles.append(title)
        if len(titles) >= 20:
            break

    return titles, "台灣院線現正熱映（雲端主機跨境自動備援）"


def crawl_agentm_reviews(movie_title: str):
    """爬取【電影神搜】相關影評與專題文章"""
    results = []
    try:
        search_url = f"https://news.agentm.tw/?s={quote(movie_title)}"
        resp = requests.get(search_url, headers=HEADERS, timeout=6)
        soup = BeautifulSoup(resp.text, "html.parser")
        for article in soup.select("article")[:4]:
            link_tag = article.select_one("h2 a, h3 a, .entry-title a")
            if not link_tag:
                continue
            title = link_tag.get_text(strip=True)
            href = link_tag.get("href", "")
            excerpt_tag = article.select_one(".entry-summary, .entry-content, p")
            snippet = (
                excerpt_tag.get_text(strip=True)[:110] + "..."
                if excerpt_tag
                else "點擊閱讀電影神搜完整影評解析。"
            )
            if title and href:
                results.append(
                    {
                        "source": "電影神搜",
                        "title": title,
                        "snippet": snippet,
                        "url": href,
                    }
                )
    except Exception:
        pass
    return results


def crawl_cheercuu_reviews(movie_title: str):
    """爬取【雀雀看電影】影評文章"""
    results = []
    try:
        search_url = f"https://cheercuu.com/?s={quote(movie_title)}"
        resp = requests.get(search_url, headers=HEADERS, timeout=6)
        soup = BeautifulSoup(resp.text, "html.parser")
        for article in soup.select("article")[:4]:
            link_tag = article.select_one("h2 a, h3 a, .entry-title a")
            if not link_tag:
                continue
            title = link_tag.get_text(strip=True)
            href = link_tag.get("href", "")
            excerpt_tag = article.select_one(".entry-summary, .entry-content, p")
            snippet = (
                excerpt_tag.get_text(strip=True)[:110] + "..."
                if excerpt_tag
                else "點擊閱讀雀雀看電影深度影評。"
            )
            if title and href:
                results.append(
                    {
                        "source": "雀雀看電影",
                        "title": title,
                        "snippet": snippet,
                        "url": href,
                    }
                )
    except Exception:
        pass
    return results


def get_taiwan_media_reviews(movie_title: str):
    """優先讀取 SQLite 快取，若無則即時啟動雙站爬蟲並寫入資料庫"""
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute(
        "SELECT source, title, snippet, url FROM review_cache WHERE movie_title = ?",
        (movie_title,),
    )
    cached = c.fetchall()
    if cached:
        conn.close()
        return [
            {"source": r[0], "title": r[1], "snippet": r[2], "url": r[3]}
            for r in cached
        ]

    crawled = crawl_agentm_reviews(movie_title) + crawl_cheercuu_reviews(movie_title)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    for item in crawled:
        c.execute(
            """
            INSERT INTO review_cache (movie_title, source, title, snippet, url, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                movie_title,
                item["source"],
                item["title"],
                item["snippet"],
                item["url"],
                now_str,
            ),
        )
    conn.commit()
    conn.close()
    return crawled


# ==========================================
# 4. TMDB API 資料擷取與已上映過濾器
# ==========================================
def tmdb_get(endpoint: str, params=None):
    if not TMDB_API_KEY or "請在這裡" in TMDB_API_KEY:
        return {}
    query_params = {"api_key": TMDB_API_KEY, "language": "zh-TW"}
    if params:
        query_params.update(params)
    try:
        resp = requests.get(f"{TMDB_BASE}{endpoint}", params=query_params, timeout=8)
        if resp.status_code == 200:
            return resp.json()
    except Exception:
        pass
    return {}


def format_movies(raw_list, only_released=True):
    """格式化電影資料，並過濾掉尚未正式上映的電影"""
    today_str = date.today().isoformat()
    cleaned = []
    seen_ids = set()
    for m in raw_list:
        mid = m.get("id")
        poster = m.get("poster_path")
        rel_date = m.get("release_date", "")
        if not mid or mid in seen_ids or not poster:
            continue
        if only_released:
            if not rel_date or rel_date > today_str:
                continue
        seen_ids.add(mid)
        cleaned.append(
            {
                "id": mid,
                "title": m.get("title") or m.get("original_title", "未命名電影"),
                "overview": m.get("overview")
                or "暫無中文劇情簡介，點擊查看詳細影評與串流資訊。",
                "poster": f"{IMG_BASE}{poster}",
                "backdrop": (
                    f"{BACKDROP_BASE}{m['backdrop_path']}"
                    if m.get("backdrop_path")
                    else f"{IMG_BASE}{poster}"
                ),
                "rating": round(float(m.get("vote_average", 0)), 1),
                "release_date": rel_date or "上映日期未知",
                "year": rel_date[:4] if len(rel_date) >= 4 else "",
            }
        )
    return cleaned


def get_genres():
    """取得電影類型並強制轉換為台灣繁體中文"""
    data = tmdb_get("/genre/movie/list")
    raw_genres = data.get("genres", [])
    if not raw_genres:
        return [{"id": gid, "name": name} for gid, name in ZH_TW_GENRE_MAP.items()]

    result = []
    for g in raw_genres:
        gid = g.get("id")
        tw_name = ZH_TW_GENRE_MAP.get(gid, g.get("name", ""))
        result.append({"id": gid, "name": tw_name})
    return result


def get_home_data():
    today_str = date.today().isoformat()

    # 1. 台灣院線現正熱映（嚴格過濾未上映）
    now_playing_raw = tmdb_get(
        "/movie/now_playing", {"region": "TW", "page": 1}
    ).get("results", [])
    now_playing = format_movies(now_playing_raw, only_released=True)

    # 2. 台灣合法串流平台熱門電影（已上映且在台灣串流上架）
    streaming_raw = tmdb_get(
        "/discover/movie",
        {
            "watch_region": "TW",
            "with_watch_monetization_types": "flatrate",
            "release_date.lte": today_str,
            "sort_by": "popularity.desc",
            "page": 1,
        },
    ).get("results", [])
    streaming_movies = format_movies(streaming_raw, only_released=True)

    # 3. 影迷高分口碑精選（已上映且評分人數充足）
    top_rated_raw = tmdb_get(
        "/discover/movie",
        {
            "region": "TW",
            "release_date.lte": today_str,
            "vote_count.gte": 400,
            "sort_by": "vote_average.desc",
            "page": 1,
        },
    ).get("results", [])
    top_rated = format_movies(top_rated_raw, only_released=True)

    hero = (
        now_playing[0]
        if now_playing
        else (streaming_movies[0] if streaming_movies else None)
    )

    sections = []
    if now_playing:
        sections.append(
            {
                "title": "台灣院線現正熱映",
                "subtitle": "同步全台戲院上映檔期",
                "movies": now_playing,
            }
        )
    if streaming_movies:
        sections.append(
            {
                "title": "台灣合法串流熱門",
                "subtitle": "Netflix、Disney+、friDay影音等正版平台熱播中",
                "movies": streaming_movies,
            }
        )
    if top_rated:
        sections.append(
            {
                "title": "高分口碑必看精選",
                "subtitle": "全球影迷高分認證佳作",
                "movies": top_rated,
            }
        )
    return hero, sections


def get_trailer_key(movie_id: int):
    """優先取得繁體中文官方 YouTube 預告片，若無則自動抓取英文官方預告片"""
    for lang in ("zh-TW", "en-US"):
        data = tmdb_get(f"/movie/{movie_id}/videos", {"language": lang})
        videos = data.get("results", [])
        yt_videos = [v for v in videos if v.get("site") == "YouTube" and v.get("key")]
        if not yt_videos:
            continue
        for v in yt_videos:
            if v.get("type") == "Trailer" and v.get("official"):
                return v["key"]
        for v in yt_videos:
            if v.get("type") == "Trailer":
                return v["key"]
        for v in yt_videos:
            if v.get("type") == "Teaser":
                return v["key"]
        return yt_videos[0]["key"]
    return None


def get_taiwan_providers(movie_id: int):
    data = tmdb_get(f"/movie/{movie_id}/watch/providers")
    tw_info = data.get("results", {}).get("TW", {})
    logo_base = "https://image.tmdb.org/t/p/w92"

    def parse_list(key):
        items = []
        for p in tw_info.get(key, []):
            items.append(
                {
                    "name": p.get("provider_name", ""),
                    "logo": (
                        f"{logo_base}{p['logo_path']}" if p.get("logo_path") else ""
                    ),
                }
            )
        return items

    return {
        "flatrate": parse_list("flatrate"),
        "rent": parse_list("rent"),
        "buy": parse_list("buy"),
        "link": tw_info.get("link", ""),
    }


def get_global_reviews(movie_id: int):
    zh_data = tmdb_get(
        f"/movie/{movie_id}/reviews", {"language": "zh-TW"}
    ).get("results", [])
    en_data = tmdb_get(
        f"/movie/{movie_id}/reviews", {"language": "en-US"}
    ).get("results", [])
    combined = zh_data + en_data
    reviews = []
    seen = set()
    for r in combined:
        rid = r.get("id")
        if rid in seen:
            continue
        seen.add(rid)
        author_details = r.get("author_details", {})
        rating = author_details.get("rating")
        content = re.sub(r"\s+", " ", r.get("content", "")).strip()
        if len(content) > 220:
            content = content[:220] + "..."
        reviews.append(
            {
                "author": r.get("author", "TMDB 影迷"),
                "rating": f"{rating}/10" if rating is not None else "未評分",
                "content": content,
                "date": r.get("created_at", "")[:10],
            }
        )
        if len(reviews) >= 5:
            break
    return reviews


# ==========================================
# 5. Netflix 風格深色響應式前端介面
# ==========================================
HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="zh-Hant">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
  <title>CinePulse 台灣院線口碑與合法串流查詢</title>
  <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/css/bootstrap.min.css" rel="stylesheet">
  <style>
    :root {
      --bg-dark: #0a0a0a;
      --bg-card: #161616;
      --accent-red: #e50914;
      --text-main: #ffffff;
      --text-muted: #a3a3a3;
    }
    * { box-sizing: border-box; }
    body {
      background-color: var(--bg-dark);
      color: var(--text-main);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Noto Sans TC", sans-serif;
      margin: 0;
      padding-bottom: calc(88px + env(safe-area-inset-bottom));
      overflow-x: hidden;
    }
    a { text-decoration: none; color: inherit; }

    /* 頂部懸浮導覽與搜尋列 */
    .top-header {
      position: sticky;
      top: 0;
      z-index: 1000;
      background: linear-gradient(180deg, rgba(10,10,10,0.96) 0%, rgba(10,10,10,0.82) 100%);
      backdrop-filter: blur(14px);
      -webkit-backdrop-filter: blur(14px);
      padding: 12px 16px;
      border-bottom: 1px solid rgba(255,255,255,0.08);
    }
    .brand-logo {
      font-weight: 900;
      font-size: 1.25rem;
      letter-spacing: 0.5px;
      color: var(--accent-red);
      display: flex;
      align-items: center;
      gap: 6px;
    }
    .search-box {
      background: rgba(255,255,255,0.1);
      border: 1px solid rgba(255,255,255,0.15);
      border-radius: 999px;
      color: #fff;
      padding: 6px 14px;
      font-size: 0.9rem;
      width: 100%;
    }
    .search-box::placeholder { color: #999; }
    .search-box:focus {
      outline: none;
      border-color: var(--accent-red);
      background: rgba(255,255,255,0.14);
    }

    /* 類型橫向滑動膠囊 */
    .genre-bar {
      display: flex;
      gap: 8px;
      overflow-x: auto;
      padding: 10px 16px;
      scrollbar-width: none;
      -webkit-overflow-scrolling: touch;
    }
    .genre-bar::-webkit-scrollbar { display: none; }
    .genre-pill {
      flex: 0 0 auto;
      padding: 6px 14px;
      border-radius: 999px;
      font-size: 0.82rem;
      font-weight: 600;
      background: rgba(255,255,255,0
