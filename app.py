import os
import re
import sqlite3
import requests
from bs4 import BeautifulSoup
from flask import Flask, render_template_string, request, redirect, url_for

app = Flask(__name__)

# 已填入你的 TMDB API Key
TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "23006828f109f93ed556370cca07abe7")
TMDB_BASE_URL = "https://api.themoviedb.org/3"
DB_NAME = "movies.db"

# TMDB 官方電影類型對照表
GENRE_MAP = {
    28: "動作",
    878: "科幻",
    16: "動畫",
    27: "恐怖",
    53: "驚悚",
    35: "喜劇",
    18: "劇情",
    10749: "愛情",
    9648: "懸疑",
    80: "犯罪",
}


# ==================== 1. 資料庫初始化 ====================
def init_db():
    conn = sqlite3.connect(DB_NAME)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS now_playing_movies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT UNIQUE NOT NULL,
            source_url TEXT NOT NULL
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS site_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL,
            title TEXT NOT NULL,
            snippet TEXT,
            url TEXT UNIQUE NOT NULL
        )
    """)
    conn.commit()
    return conn


# ==================== 2. 多網站爬蟲模組（開眼電影網 + 電影神搜 + 雀雀看電影） ====================
def crawl_atmovies():
    """爬蟲 1：開眼電影網（台灣院線熱映片單）"""
    conn = init_db()
    c = conn.cursor()
    url = "http://www.atmovies.com.tw/movie/now/"
    headers = {"User-Agent": "Mozilla/5.0"}

    print("正在從開眼電影網擷取院線熱映片單...")
    try:
        res = requests.get(url, headers=headers, timeout=8)
        res.encoding = res.apparent_encoding
        soup = BeautifulSoup(res.text, "html.parser")

        movie_pattern = re.compile(r"^/movie/f[a-zA-Z0-9]+/?$")
        seen = set()
        for a_tag in soup.find_all("a", href=movie_pattern):
            raw_title = a_tag.get_text(strip=True)
            if not raw_title or len(raw_title) < 2 or raw_title in seen:
                continue
            seen.add(raw_title)
            full_url = "http://www.atmovies.com.tw" + a_tag["href"]
            c.execute(
                "INSERT OR IGNORE INTO now_playing_movies (title, source_url) VALUES (?, ?)",
                (raw_title, full_url),
            )
        conn.commit()
    except Exception as e:
        print(f"開眼電影網擷取異常：{e}")
    finally:
        conn.close()


def crawl_review_sites(keyword=None):
    """爬蟲 2 & 3：台灣影評網站（電影神搜、雀雀看電影）"""
    conn = init_db()
    c = conn.cursor()
    headers = {"User-Agent": "Mozilla/5.0"}

    targets = [
        (
            "電影神搜",
            f"https://news.agentm.tw/?s={keyword}" if keyword else "https://news.agentm.tw/category/movie-review/",
        ),
        (
            "雀雀看電影",
            f"https://cheercut.com/?s={keyword}" if keyword else "https://cheercut.com/",
        ),
    ]

    for site_name, target_url in targets:
        print(f"正在從【{site_name}】擷取影評文章...")
        try:
            res = requests.get(target_url, headers=headers, timeout=6)
            if res.status_code != 200:
                continue
            soup = BeautifulSoup(res.text, "html.parser")

            articles = soup.find_all("article")
            for art in articles[:10]:
                heading = art.find(["h2", "h3"])
                a_tag = heading.find("a") if heading else art.find("a")
                if not a_tag or not a_tag.get("href"):
                    continue

                title = a_tag.get_text(strip=True)
                link = a_tag["href"]
                if not title or len(title) < 4 or not link.startswith("http"):
                    continue

                p_tag = art.find("p")
                snippet = p_tag.get_text(strip=True) if p_tag else "點擊連結查看完整影評解析。"
                if len(snippet) > 120:
                    snippet = snippet[:120] + "..."

                c.execute(
                    "INSERT OR IGNORE INTO site_reviews (source, title, snippet, url) VALUES (?, ?, ?, ?)",
                    (site_name, title, snippet, link),
                )
            conn.commit()
        except Exception as e:
            print(f"{site_name} 擷取異常：{e}")

    conn.close()


def ensure_db_ready():
    conn = init_db()
    movie_cnt = conn.execute("SELECT COUNT(*) FROM now_playing_movies").fetchone()[0]
    review_cnt = conn.execute("SELECT COUNT(*) FROM site_reviews").fetchone()[0]
    conn.close()

    if movie_cnt == 0:
        crawl_atmovies()
    if review_cnt == 0:
        crawl_review_sites()


def get_now_playing_list():
    conn = init_db()
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT title, source_url FROM now_playing_movies ORDER BY id ASC").fetchall()
    conn.close()
    return rows


def query_site_reviews(keyword=None, limit=12):
    conn = init_db()
    conn.row_factory = sqlite3.Row
    if keyword:
        rows = conn.execute(
            "SELECT source, title, snippet, url FROM site_reviews WHERE title LIKE ? OR snippet LIKE ? ORDER BY id DESC LIMIT ?",
            (f"%{keyword}%", f"%{keyword}%", limit),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT source, title, snippet, url FROM site_reviews ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
    conn.close()
    return rows


# ==================== 3. TMDB API 串接模組 ====================
def classify_rating(score):
    if score is None:
        return "影評短評"
    if score >= 7.0:
        return "好評推薦"
    elif score >= 5.0:
        return "評價持平"
    return "負評勸退"


def format_poster_cards(raw_list, limit=12, default_badge="熱門推薦"):
    cards = []
    for m in raw_list[:limit]:
        if not m.get("poster_path"):
            continue
        score = round(m.get("vote_average") or 0, 1)
        g_names = [GENRE_MAP[gid] for gid in m.get("genre_ids", []) if gid in GENRE_MAP]
        badge_text = "好評推薦" if score >= 7.5 else (f"★ {score}" if score > 0 else default_badge)
        cards.append({
            "title": m.get("title"),
            "original_title": m.get("original_title"),
            "release_date": m.get("release_date") or "未知",
            "vote_average": score,
            "is_top": score >= 7.3,
            "badge": badge_text,
            "poster_url": f"https://image.tmdb.org/t/p/w500{m['poster_path']}",
            "genres": g_names,
        })
    return cards


def fetch_tmdb_list(endpoint, extra_params=None, limit=12, default_badge="最新上線"):
    params = {"api_key": TMDB_API_KEY, "language": "zh-TW", "region": "TW"}
    if extra_params:
        params.update(extra_params)
    try:
        res = requests.get(f"{TMDB_BASE_URL}/{endpoint}", params=params, timeout=5).json()
        return format_poster_cards(res.get("results", []), limit=limit, default_badge=default_badge)
    except Exception:
        return []


def fetch_home_carousels():
    """取得 Netflix 風格首頁多排橫向海報牆"""
    return {
        "top10": fetch_tmdb_list("trending/movie/day", limit=10, default_badge="本日熱門"),
        "now_playing": fetch_tmdb_list("movie/now_playing", limit=12, default_badge="院線熱映"),
        "thriller": fetch_tmdb_list(
            "discover/movie",
            {"sort_by": "popularity.desc", "with_genres": "53,9648", "vote_count.gte": 50},
            limit=12,
            default_badge="燒腦必看",
        ),
        "emotion": fetch_tmdb_list(
            "discover/movie",
            {"sort_by": "popularity.desc", "with_genres": "18,10749", "vote_count.gte": 50},
            limit=12,
            default_badge="口碑佳作",
        ),
        "horror": fetch_tmdb_list(
            "discover/movie",
            {"sort_by": "popularity.desc", "with_genres": "27", "vote_count.gte": 50},
            limit=12,
            default_badge="高能驚嚇",
        ),
    }


def fetch_movies_by_genre(genre_id):
    return fetch_tmdb_list(
        "discover/movie",
        {"sort_by": "popularity.desc", "with_genres": genre_id, "vote_count.gte": 20},
        limit=20,
        default_badge="精選推薦",
    )


def fetch_tmdb_movie(keyword):
    if not TMDB_API_KEY or "請在這裡" in TMDB_API_KEY:
        return {"error": "尚未設定 TMDB API 金鑰，請先填入你的金鑰！"}

    try:
        search_res = requests.get(
            f"{TMDB_BASE_URL}/search/movie",
            params={"api_key": TMDB_API_KEY, "query": keyword, "language": "zh-TW"},
            timeout=6,
        )
        if search_res.status_code == 401:
            return {"error": "TMDB API 金鑰無效（401 Unauthorized），請確認是否複製正確。"}

        results = search_res.json().get("results", [])
        if not results:
            return None

        movie = results[0]
        movie_id = movie["id"]

        detail_res = requests.get(
            f"{TMDB_BASE_URL}/movie/{movie_id}",
            params={
                "api_key": TMDB_API_KEY,
                "language": "zh-TW",
                "append_to_response": "watch/providers,release_dates,recommendations",
            },
            timeout=6,
        ).json()

        tw_providers = detail_res.get("watch/providers", {}).get("results", {}).get("TW", {})
        genres = detail_res.get("genres", [])

        tw_release_date = None
        for country in detail_res.get("release_dates", {}).get("results", []):
            if country.get("iso_3166_1") == "TW":
                dates = country.get("release_dates", [])
                theatrical = [d for d in dates if d.get("type") in (3, 2) and d.get("release_date")]
                chosen = theatrical[0] if theatrical else (dates[0] if dates else None)
                if chosen and chosen.get("release_date"):
                    tw_release_date = chosen["release_date"][:10]
                break

        # 同系列電影（例如復仇者聯盟系列）
        collection_info = detail_res.get("belongs_to_collection")
        collection_name = ""
        series_movies = []
        series_ids = {movie_id}

        if collection_info and collection_info.get("id"):
            col_id = collection_info["id"]
            collection_name = collection_info.get("name", "同系列電影")
            col_res = requests.get(
                f"{TMDB_BASE_URL}/collection/{col_id}",
                params={"api_key": TMDB_API_KEY, "language": "zh-TW"},
                timeout=6,
            ).json()

            parts = sorted(
                col_res.get("parts", []),
                key=lambda x: x.get("release_date") or "9999-12-31",
            )
            for p in parts:
                if p.get("id") == movie_id:
                    continue
                series_ids.add(p.get("id"))
                score = round(p.get("vote_average") or 0, 1)
                series_movies.append({
                    "title": p.get("title"),
                    "release_date": p.get("release_date") or "未定",
                    "vote_average": score,
                    "is_top": score >= 7.3,
                    "badge": (p.get("release_date") or "")[:4] or "系列作",
                    "poster_url": f"https://image.tmdb.org/t/p/w500{p['poster_path']}" if p.get("poster_path") else "",
                })

        # 相關推薦電影
        related_movies = []
        for rec in detail_res.get("recommendations", {}).get("results", []):
            if rec.get("id") in series_ids or not rec.get("poster_path"):
                continue
            score = round(rec.get("vote_average") or 0, 1)
            related_movies.append({
                "title": rec.get("title"),
                "release_date": rec.get("release_date") or "未知",
                "vote_average": score,
                "is_top": score >= 7.3,
                "badge": f"★ {score}" if score > 0 else "推薦",
                "poster_url": f"https://image.tmdb.org/t/p/w500{rec['poster_path']}",
            })
            if len(related_movies) >= 10:
                break

        # TMDB 全球影評
        reviews_res = requests.get(
            f"{TMDB_BASE_URL}/movie/{movie_id}/reviews",
            params={"api_key": TMDB_API_KEY},
            timeout=6,
        ).json()

        parsed_reviews = []
        stats = {"好評推薦": 0, "評價持平": 0, "負評勸退": 0}

        for r in reviews_res.get("results", [])[:8]:
            rating = r.get("author_details", {}).get("rating")
            sentiment = classify_rating(rating)
            if sentiment in stats:
                stats[sentiment] += 1

            content = r.get("content", "").strip()
            snippet = content[:150] + "..." if len(content) > 150 else content

            parsed_reviews.append({
                "author": r.get("author", "匿名影評人"),
                "rating": rating,
                "sentiment": sentiment,
                "snippet": snippet,
                "date": (r.get("created_at") or "")[:10],
                "url": r.get("url", "#"),
            })

        vote_avg = round(movie.get("vote_average") or 0, 1)
        rated_total = sum(stats.values())

        if rated_total > 0:
            pct = {
                "好評推薦": round(stats["好評推薦"] / rated_total * 100, 1),
                "評價持平": round(stats["評價持平"] / rated_total * 100, 1),
                "負評勸退": round(stats["負評勸退"] / rated_total * 100, 1),
            }
            is_estimated = False
        elif vote_avg > 0:
            good_pct = round(vote_avg * 10, 1)
            mid_pct = round(100 - good_pct, 1)
            pct = {"好評推薦": good_pct, "評價持平": mid_pct, "負評勸退": 0}
            is_estimated = True
        else:
            pct = {"好評推薦": 0, "評價持平": 0, "負評勸退": 0}
            is_estimated = True

        return {
            "title": movie.get("title"),
            "original_title": movie.get("original_title"),
            "release_date": tw_release_date or movie.get("release_date") or "未知",
            "is_tw_date": bool(tw_release_date),
            "vote_average": vote_avg,
            "vote_count": movie.get("vote_count") or 0,
            "genres": genres,
            "overview": movie.get("overview") or "暫無中文劇情簡介。",
            "poster_url": f"https://image.tmdb.org/t/p/w500{movie['poster_path']}" if movie.get("poster_path") else "",
            "backdrop_url": f"https://image.tmdb.org/t/p/w780{movie['backdrop_path']}" if movie.get("backdrop_path") else "",
            "flatrate": tw_providers.get("flatrate", []),
            "rent": tw_providers.get("rent", []),
            "watch_link": tw_providers.get("link", ""),
            "reviews": parsed_reviews,
            "pct": pct,
            "rated_total": rated_total,
            "is_estimated": is_estimated,
            "collection_name": collection_name,
            "series_movies": series_movies,
            "related_movies": related_movies,
        }
    except Exception as e:
        return {"error": f"連線 TMDB API 發生錯誤：{e}"}


# ==================== 4. Netflix 風格暗黑 UI 模板 ====================
HTML_TEMPLATE = r"""
<!DOCTYPE html>
<html lang="zh-TW">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0">
    <title>M 電影口碑與台灣串流查詢器</title>
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <style>
        :root {
            --nf-black: #000000;
            --nf-dark: #141414;
            --nf-card: #1c1c1c;
            --nf-red: #E50914;
            --nf-gray: #999999;
        }
        body {
            background-color: var(--nf-black);
            color: #ffffff;
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
            padding-bottom: 95px; /* 預留底部懸浮導覽列空間 */
            overflow-x: hidden;
        }
        /* 頂部 Netflix 風格導覽列 */
        .nf-topbar {
            position: sticky;
            top: 0;
            z-index: 1000;
            background: linear-gradient(to bottom, rgba(0,0,0,0.95) 65%, rgba(0,0,0,0));
            padding: 12px 16px 8px 16px;
        }
        .nf-logo {
            color: var(--nf-red);
            font-weight: 900;
            font-size: 1.85rem;
            line-height: 1;
            letter-spacing: -1px;
            text-shadow: 0 2px 8px rgba(229, 9, 20, 0.45);
        }
        /* 類型膠囊列 */
        .nf-pills {
            display: flex;
            gap: 8px;
            overflow-x: auto;
            padding: 4px 16px 12px 16px;
            scrollbar-width: none;
        }
        .nf-pills::-webkit-scrollbar { display: none; }
        .nf-pill {
            white-space: nowrap;
            border: 1px solid rgba(255,255,255,0.28);
            color: #e5e5e5;
            background: rgba(255,255,255,0.06);
            border-radius: 999px;
            padding: 5px 14px;
            font-size: 0.85rem;
            text-decoration: none;
            transition: all 0.2s;
        }
        .nf-pill.active, .nf-pill:hover {
            background: #ffffff;
            color: #000000;
            border-color: #ffffff;
            font-weight: 700;
        }
        /* 橫向滑動海報牆 */
        .nf-section {
            margin-bottom: 24px;
        }
        .nf-section-title {
            font-size: 1.15rem;
            font-weight: 700;
            padding: 0 16px;
            margin-bottom: 10px;
            color: #f5f5f5;
        }
        .nf-row {
            display: flex;
            gap: 10px;
            overflow-x: auto;
            padding: 0 16px 6px 16px;
            scroll-snap-type: x mandatory;
            scrollbar-width: none;
        }
        .nf-row::-webkit-scrollbar { display: none; }
        .nf-poster-card {
            position: relative;
            flex: 0 0 116px;
            aspect-ratio: 2 / 3;
            border-radius: 6px;
            overflow: hidden;
            background: #222;
            scroll-snap-align: start;
            text-decoration: none;
            transition: transform 0.2s;
        }
        @media (min-width: 768px) {
            .nf-poster-card { flex: 0 0 160px; }
        }
        .nf-poster-card:active { transform: scale(0.96); }
        .nf-poster-card img {
            width: 100%;
            height: 100%;
            object-fit: cover;
            display: block;
        }
        /* 右上角 TOP 10 紅角標 */
        .nf-top-badge {
            position: absolute;
            top: 0;
            right: 0;
            background: var(--nf-red);
            color: #fff;
            font-size: 0.6rem;
            font-weight: 900;
            line-height: 1.05;
            padding: 3px 5px;
            text-align: center;
            border-bottom-left-radius: 4px;
            box-shadow: -1px 1px 4px rgba(0,0,0,0.6);
        }
        /* 底部「最新上線 / 好評推薦」紅色標籤 */
        .nf-bottom-tag {
            position: absolute;
            bottom: 0;
            left: 50%;
            transform: translateX(-50%);
            background: var(--nf-red);
            color: #fff;
            font-size: 0.68rem;
            font-weight: 700;
            padding: 2px 8px;
            border-top-left-radius: 4px;
            border-top-right-radius: 4px;
            white-space: nowrap;
            box-shadow: 0 -2px 6px rgba(0,0,0,0.65);
        }
        /* Top 10 巨大排行數字樣式 */
        .nf-rank-item {
            position: relative;
            flex: 0 0 146px;
            display: flex;
            align-items: flex-end;
            justify-content: flex-end;
            text-decoration: none;
            scroll-snap-align: start;
        }
        @media (min-width: 768px) {
            .nf-rank-item { flex: 0 0 195px; }
        }
        .nf-rank-num {
            position: absolute;
            left: -2px;
            bottom: -10px;
            font-size: 5.4rem;
            font-weight: 900;
            line-height: 0.85;
            color: #000000;
            -webkit-text-stroke: 2px #777777;
            z-index: 1;
            user-select: none;
        }
        .nf-rank-poster {
            position: relative;
            z-index: 2;
            width: 106px;
            aspect-ratio: 2 / 3;
            border-radius: 6px;
            overflow: hidden;
            background: #222;
        }
        @media (min-width: 768px) {
            .nf-rank-poster { width: 145px; }
        }
        .nf-rank-poster img {
            width: 100%;
            height: 100%;
            object-fit: cover;
        }
        /* 深色卡片與搜尋框 */
        .nf-dark-card {
            background-color: var(--nf-dark);
            border: 1px solid rgba(255,255,255,0.08);
            border-radius: 12px;
        }
        .nf-search-input {
            background-color: #222222 !important;
            border: 1px solid #333333 !important;
            color: #ffffff !important;
            border-radius: 999px;
            padding-left: 16px;
        }
        .nf-search-input::placeholder { color: #888888; }
        /* 底部懸浮毛玻璃導覽列（還原截圖底部設計） */
        .nf-bottom-nav {
            position: fixed;
            bottom: 14px;
            left: 50%;
            transform: translateX(-50%);
            width: calc(100% - 32px);
            max-width: 440px;
            background: rgba(32, 32, 35, 0.82);
            backdrop-filter: blur(18px);
            -webkit-backdrop-filter: blur(18px);
            border: 1px solid rgba(255, 255, 255, 0.14);
            border-radius: 999px;
            display: flex;
            justify-content: space-around;
            align-items: center;
            padding: 8px 10px;
            z-index: 1050;
            box-shadow: 0 10px 28px rgba(0, 0, 0, 0.85);
        }
        .nf-nav-btn {
            color: #9a9a9e;
            text-decoration: none;
            display: flex;
            flex-direction: column;
            align-items: center;
            font-size: 0.68rem;
            gap: 2px;
            padding: 4px 12px;
            border-radius: 999px;
            background: transparent;
            border: none;
        }
        .nf-nav-btn.active {
            color: #ffffff;
            background: rgba(255, 255, 255, 0.12);
            font-weight: 700;
        }
        .nf-nav-icon { font-size: 1.15rem; line-height: 1.1; }
    </style>
</head>
<body>

<!-- 頂部導覽與搜尋列 -->
<div class="nf-topbar">
    <div class="d-flex justify-content-between align-items-center mb-2">
        <a href="/" class="text-decoration-none d-flex align-items-center gap-2">
            <span class="nf-logo">M</span>
            <span class="fw-bold text-white fs-5">首頁・影評串流通</span>
        </a>
        <form action="/refresh" method="post" class="m-0">
            <button type="submit" class="btn btn-sm text-white-50 border border-secondary rounded-pill px-3" style="font-size: 0.78rem;">
                🔄 更新爬蟲
            </button>
        </form>
    </div>

    <!-- 搜尋輸入框 -->
    <form class="d-flex gap-2" method="get" action="/">
        <input id="searchInput" type="text" name="q" class="form-control nf-search-input"
               placeholder="🔍 搜尋電影（如：復仇者聯盟4、沙丘、愛你致死）" value="{{ keyword }}">
        <button type="submit" class="btn btn-danger rounded-pill px-3 fw-bold text-nowrap" style="background-color: #E50914;">
            搜尋
        </button>
    </form>
</div>

<!-- 電影類型橫向滑動膠囊列 -->
<div class="nf-pills">
    <a href="/" class="nf-pill {% if not selected_genre and not keyword %}active{% endif %}">全部總覽</a>
    {% for gid, gname in genre_map.items() %}
    <a href="/?genre={{ gid }}" class="nf-pill {% if selected_genre == gid %}active{% endif %}">{{ gname }}</a>
    {% endfor %}
</div>

<!-- ==================== 模式 A：依類型篩選（網格海報牆） ==================== -->
{% if selected_genre and genre_movies %}
<div class="px-3 mb-4">
    <h5 class="fw-bold mb-3">🏷️ 「{{ genre_map.get(selected_genre, '精選') }}」熱門片單</h5>
    <div class="row g-2">
        {% for gm in genre_movies %}
        <div class="col-4 col-md-2">
            <a href="/?q={{ gm.title }}" class="nf-poster-card d-block w-100">
                {% if gm.is_top %}<div class="nf-top-badge">TOP<br>10</div>{% endif %}
                <img src="{{ gm.poster_url }}" alt="{{ gm.title }}">
                <div class="nf-bottom-tag">{{ gm.badge }}</div>
            </a>
            <div class="small text-truncate mt-1 text-light fw-semibold">{{ gm.title }}</div>
        </div>
        {% endfor %}
    </div>
</div>
{% endif %}

<!-- ==================== 模式 B：單一電影詳細介紹與串流口碑 ==================== -->
{% if movie and movie.error %}
    <div class="mx-3 alert alert-danger">{{ movie.error }}</div>
{% elif keyword and movie %}
<div class="px-3">
    <!-- 電影主視覺卡片 -->
    <div class="nf-dark-card overflow-hidden mb-3">
        {% if movie.backdrop_url %}
        <div style="position: relative; height: 190px; overflow: hidden;">
            <img src="{{ movie.backdrop_url }}" style="width: 100%; height: 100%; object-fit: cover; opacity: 0.65;">
            <div style="position: absolute; inset: 0; background: linear-gradient(to top, #141414 8%, transparent 90%);"></div>
        </div>
        {% endif %}
        <div class="p-3 {% if movie.backdrop_url %}pt-0{% endif %}" style="{% if movie.backdrop_url %}margin-top: -45px; position: relative; z-index: 2;{% endif %}">
            <div class="d-flex gap-3 align-items-end mb-3">
                {% if movie.poster_url %}
                <img src="{{ movie.poster_url }}" style="width: 96px; border-radius: 6px; box-shadow: 0 4px 14px rgba(0,0,0,0.8);">
                {% endif %}
                <div>
                    <h4 class="fw-bold mb-1">{{ movie.title }}</h4>
                    <div class="small text-secondary mb-2">{{ movie.original_title }}</div>
                    <div class="d-flex flex-wrap gap-1 align-items-center">
                        <span class="badge text-bg-success">★ {{ movie.vote_average }} 評分</span>
                        <span class="badge bg-dark border border-secondary">
                            {% if movie.is_tw_date %}台灣上映 {% endif %}{{ movie.release_date }}
                        </span>
                    </div>
                </div>
            </div>

            <!-- 電影類型標籤 -->
            {% if movie.genres %}
            <div class="d-flex flex-wrap gap-1 mb-2">
                {% for g in movie.genres %}
                <a href="/?genre={{ g.id }}" class="badge rounded-pill text-decoration-none" style="background: #2a2a2a; color: #ddd;">
                    # {{ g.name }}
                </a>
                {% endfor %}
            </div>
            {% endif %}

            <p class="small text-light opacity-75 mb-3" style="line-height: 1.6;">{{ movie.overview }}</p>

            <!-- 台灣合法串流平台 -->
            <div class="p-2 rounded" style="background: #1d1d1d;">
                <div class="small fw-bold text-white mb-2">📺 台灣合法串流平台（訂閱制）：</div>
                {% if movie.flatrate %}
                    <div class="d-flex flex-wrap gap-2 mb-2">
                    {% for p in movie.flatrate %}
                        <span class="badge bg-danger d-flex align-items-center gap-2 p-2">
                            <img src="https://image.tmdb.org/t/p/w92{{ p.logo_path }}" width="20" height="20" class="rounded">
                            {{ p.provider_name }}
                        </span>
                    {% endfor %}
                    </div>
                {% else %}
                    <div class="small text-secondary mb-2">尚未登上台灣訂閱制串流（可能仍在院線熱映或僅提供數位租借）。</div>
                {% endif %}

                {% if movie.rent %}
                    <div class="small fw-bold text-white mt-2 mb-1">🎟️ 單片數位租借：</div>
                    <div class="d-flex flex-wrap gap-2">
                    {% for p in movie.rent %}
                        <span class="badge bg-secondary d-flex align-items-center gap-2 p-2">
                            <img src="https://image.tmdb.org/t/p/w92{{ p.logo_path }}" width="18" height="18" class="rounded">
                            {{ p.provider_name }}
                        </span>
                    {% endfor %}
                    </div>
                {% endif %}
            </div>
        </div>
    </div>

    <!-- 綜合口碑統計條 -->
    <div class="nf-dark-card p-3 mb-3">
        <div class="fw-bold mb-2">
            📊 綜合影評與觀影口碑統計
            <span class="small text-secondary fw-normal">
                {% if not movie.is_estimated %}（{{ movie.rated_total }} 篇給分影評）{% elif movie.vote_average > 0 %}（{{ movie.vote_count }} 人評分換算）{% endif %}
            </span>
        </div>
        {% if movie.pct['好評推薦'] > 0 or movie.pct['評價持平'] > 0 or movie.pct['負評勸退'] > 0 %}
            <div class="progress bg-dark" style="height: 26px; font-size: 0.8rem;">
                <div class="progress-bar bg-success fw-bold" style="width: {{ movie.pct['好評推薦'] }}%">好評 {{ movie.pct['好評推薦'] }}%</div>
                <div class="progress-bar bg-warning text-dark fw-bold" style="width: {{ movie.pct['評價持平'] }}%">持平 {{ movie.pct['評價持平'] }}%</div>
                <div class="progress-bar bg-danger fw-bold" style="width: {{ movie.pct['負評勸退'] }}%">負評 {{ movie.pct['負評勸退'] }}%</div>
            </div>
        {% else %}
            <div class="small text-secondary">此片尚未正式上映，暫無觀眾評分數據。</div>
        {% endif %}
    </div>

    <!-- 雙欄影評（台灣影評爬蟲 vs 全球觀眾影評） -->
    <div class="row g-3 mb-4">
        <div class="col-md-6">
            <div class="nf-dark-card p-3 h-100">
                <div class="fw-bold mb-2">🇹🇼 台灣影評專文（電影神搜／雀雀看電影）</div>
                {% for sr in site_reviews %}
                <div class="py-2 border-bottom border-secondary border-opacity-25">
                    <span class="badge bg-danger mb-1">{{ sr.source }}</span>
                    <div><a href="{{ sr.url }}" target="_blank" class="text-white fw-bold text-decoration-none small">{{ sr.title }} ↗</a></div>
                    <div class="text-secondary" style="font-size: 0.78rem;">{{ sr.snippet }}</div>
                </div>
                {% else %}
                <div class="small text-secondary py-2">台灣影評網站目前尚無此片專題文章。</div>
                {% endfor %}
            </div>
        </div>

        <div class="col-md-6">
            <div class="nf-dark-card p-3 h-100">
                <div class="fw-bold mb-2">🌍 全球影評與觀眾短評（TMDB API）</div>
                {% for r in movie.reviews %}
                <div class="py-2 border-bottom border-secondary border-opacity-25">
                    <div class="d-flex justify-content-between align-items-center mb-1">
                        <span class="badge {% if r.sentiment == '好評推薦' %}bg-success{% elif r.sentiment == '負評勸退' %}bg-danger{% else %}bg-secondary{% endif %}">
                            {{ r.sentiment }}{% if r.rating %} {{ r.rating }}/10{% endif %}
                        </span>
                        <small class="text-secondary">{{ r.author }}</small>
                    </div>
                    <div class="text-secondary" style="font-size: 0.78rem;">{{ r.snippet }}</div>
                </div>
                {% else %}
                <div class="small text-secondary py-2">TMDB 尚無此片的長篇影評紀錄。</div>
                {% endfor %}
            </div>
        </div>
    </div>
</div>

<!-- 同系列作品橫向海報牆（例如查復仇者聯盟4顯示1-3集） -->
{% if movie.series_movies %}
<div class="nf-section">
    <div class="nf-section-title">🎞️ 同系列作品：{{ movie.collection_name }}</div>
    <div class="nf-row">
        {% for sm in movie.series_movies %}
        <a href="/?q={{ sm.title }}" class="nf-poster-card">
            {% if sm.is_top %}<div class="nf-top-badge">TOP<br>10</div>{% endif %}
            <img src="{{ sm.poster_url }}" alt="{{ sm.title }}">
            <div class="nf-bottom-tag">{{ sm.badge }}</div>
        </a>
        {% endfor %}
    </div>
</div>
{% endif %}

<!-- 相關推薦電影橫向海報牆 -->
{% if movie.related_movies %}
<div class="nf-section">
    <div class="nf-section-title">🎯 相關推薦電影</div>
    <div class="nf-row">
        {% for rm in movie.related_movies %}
        <a href="/?q={{ rm.title }}" class="nf-poster-card">
            {% if rm.is_top %}<div class="nf-top-badge">TOP<br>10</div>{% endif %}
            <img src="{{ rm.poster_url }}" alt="{{ rm.title }}">
            <div class="nf-bottom-tag">{{ rm.badge }}</div>
        </a>
        {% endfor %}
    </div>
</div>
{% endif %}

{% elif keyword %}
    <div class="mx-3 alert alert-warning">找不到「{{ keyword }}」的相關電影，請嘗試輸入更準確的片名。</div>
{% endif %}

<!-- ==================== 模式 C：首頁 Netflix 風格多排橫向海報牆 ==================== -->
{% if not keyword and not selected_genre %}

<!-- 1. 台灣院線強檔（最新上線） -->
{% if carousels.now_playing %}
<div id="nowPlayingSection" class="nf-section">
    <div class="nf-section-title">🔥 台灣院線熱映強檔</div>
    <div class="nf-row">
        {% for m in carousels.now_playing %}
        <a href="/?q={{ m.title }}" class="nf-poster-card">
            {% if m.is_top %}<div class="nf-top-badge">TOP<br>10</div>{% endif %}
            <img src="{{ m.poster_url }}" alt="{{ m.title }}">
            <div class="nf-bottom-tag">最新上映</div>
        </a>
        {% endfor %}
    </div>
</div>
{% endif %}

<!-- 2. 懸疑驚悚・燒腦推薦 -->
{% if carousels.thriller %}
<div class="nf-section">
    <div class="nf-section-title">🕵️ 懸疑驚悚・燒腦必看電影</div>
    <div class="nf-row">
        {% for m in carousels.thriller %}
        <a href="/?q={{ m.title }}" class="nf-poster-card">
            {% if m.is_top %}<div class="nf-top-badge">TOP<br>10</div>{% endif %}
            <img src="{{ m.poster_url }}" alt="{{ m.title }}">
            <div class="nf-bottom-tag">{{ m.badge }}</div>
        </a>
        {% endfor %}
    </div>
</div>
{% endif %}

<!-- 3. 滿載各種情感・口碑劇情 -->
{% if carousels.emotion %}
<div class="nf-section">
    <div class="nf-section-title">💖 滿載各種情感的口碑電影</div>
    <div class="nf-row">
        {% for m in carousels.emotion %}
        <a href="/?q={{ m.title }}" class="nf-poster-card">
            {% if m.is_top %}<div class="nf-top-badge">TOP<br>10</div>{% endif %}
            <img src="{{ m.poster_url }}" alt="{{ m.title }}">
            <div class="nf-bottom-tag">{{ m.badge }}</div>
        </a>
        {% endfor %}
    </div>
</div>
{% endif %}

<!-- 4. 恐怖名人堂 -->
{% if carousels.horror %}
<div class="nf-section">
    <div class="nf-section-title">👻 恐怖名人堂</div>
    <div class="nf-row">
        {% for m in carousels.horror %}
        <a href="/?q={{ m.title }}" class="nf-poster-card">
            {% if m.is_top %}<div class="nf-top-badge">TOP<br>10</div>{% endif %}
            <img src="{{ m.poster_url }}" alt="{{ m.title }}">
            <div class="nf-bottom-tag">{{ m.badge }}</div>
        </a>
        {% endfor %}
    </div>
</div>
{% endif %}

<!-- 5. 榮登本日台灣 Top 10 熱門電影（巨大數字排行橫向牆） -->
{% if carousels.top10 %}
<div class="nf-section">
    <div class="nf-section-title">🏆 榮登本日台灣 Top 10 熱門電影</div>
    <div class="nf-row" style="padding-bottom: 14px;">
        {% for m in carousels.top10 %}
        <a href="/?q={{ m.title }}" class="nf-rank-item">
            <span class="nf-rank-num">{{ loop.index }}</span>
            <div class="nf-rank-poster">
                <img src="{{ m.poster_url }}" alt="{{ m.title }}">
                <div class="nf-bottom-tag">{{ m.badge }}</div>
            </div>
        </a>
        {% endfor %}
    </div>
</div>
{% endif %}

<!-- 6. 爬蟲資料區：開眼電影網院線片單 + 台灣影評網站專文 -->
<div id="reviewsSection" class="px-3 mt-4">
    <div class="nf-dark-card p-3 mb-3">
        <div class="fw-bold mb-2">🎟️ 開眼電影網・即時院線片單（爬蟲收錄）</div>
        <div class="d-flex flex-wrap gap-2">
            {% for m in now_playing %}
            <a href="/?q={{ m.title }}" class="nf-pill" style="font-size: 0.78rem;">{{ m.title }}</a>
            {% endfor %}
        </div>
    </div>

    <div class="nf-dark-card p-3">
        <div class="fw-bold mb-2">📰 台灣影評網站最新專文（電影神搜／雀雀看電影）</div>
        {% for sr in latest_site_reviews %}
        <div class="py-2 border-bottom border-secondary border-opacity-25">
            <span class="badge bg-danger me-1">{{ sr.source }}</span>
            <a href="{{ sr.url }}" target="_blank" class="text-white fw-bold text-decoration-none small">{{ sr.title }} ↗</a>
            <div class="text-secondary mt-1" style="font-size: 0.78rem;">{{ sr.snippet }}</div>
        </div>
        {% endfor %}
    </div>
</div>
{% endif %}

<!-- 底部懸浮毛玻璃導覽列（還原截圖底部設計） -->
<nav class="nf-bottom-nav">
    <a href="/" class="nf-nav-btn {% if not keyword and not selected_genre %}active{% endif %}">
        <span class="nf-nav-icon">🏠</span>
        <span>首頁</span>
    </a>
    <a href="/#nowPlayingSection" class="nf-nav-btn">
        <span class="nf-nav-icon">🎬</span>
        <span>院線強檔</span>
    </a>
    <button type="button" class="nf-nav-btn {% if keyword %}active{% endif %}" onclick="window.scrollTo({top:0, behavior:'smooth'}); document.getElementById('searchInput').focus();">
        <span class="nf-nav-icon">🔍</span>
        <span>搜尋</span>
    </button>
    <a href="/#reviewsSection" class="nf-nav-btn">
        <span class="nf-nav-icon">📝</span>
        <span>影評庫</span>
    </a>
</nav>

</body>
</html>
"""


# ==================== 5. 網站路由 ====================
@app.route("/")
def index():
    ensure_db_ready()
    keyword = request.args.get("q", "").strip()
    selected_genre = request.args.get("genre", type=int)

    movie_info = None
    site_reviews = []
    genre_movies = []
    carousels = {}
    now_playing = []
    latest_site_reviews = []

    if keyword:
        movie_info = fetch_tmdb_movie(keyword)
        site_reviews = query_site_reviews(keyword)
        if len(site_reviews) == 0:
            crawl_review_sites(keyword)
            site_reviews = query_site_reviews(keyword)
    elif selected_genre:
        genre_movies = fetch_movies_by_genre(selected_genre)
    else:
        carousels = fetch_home_carousels()
        now_playing = get_now_playing_list()
        latest_site_reviews = query_site_reviews(limit=8)

    return render_template_string(
        HTML_TEMPLATE,
        keyword=keyword,
        selected_genre=selected_genre,
        genre_map=GENRE_MAP,
        genre_movies=genre_movies,
        movie=movie_info,
        site_reviews=site_reviews,
        carousels=carousels,
        now_playing=now_playing,
        latest_site_reviews=latest_site_reviews,
    )


@app.route("/refresh", methods=["POST"])
def refresh():
    crawl_atmovies()
    crawl_review_sites()
    return redirect(url_for("index"))


if __name__ == "__main__":
    ensure_db_ready()
    app.run(debug=True)
