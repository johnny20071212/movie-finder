import json
import os
import re
import sqlite3
from datetime import date, datetime, timedelta
from urllib.parse import quote

import requests
from bs4 import BeautifulSoup
from flask import Flask, redirect, render_template_string, request

try:
    import psycopg2

    HAS_PSYCOPG2 = True
except ImportError:
    HAS_PSYCOPG2 = False

app = Flask(__name__)

# ==========================================
# 1. API 金鑰與雲端資料庫連線設定
# ==========================================
TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "23006828f109f93ed556370cca07abe7").strip()
OMDB_API_KEY = os.environ.get("OMDB_API_KEY", "").strip()
YOUTUBE_API_KEY = os.environ.get("AIzaSyB1Z4Im7Eypx5RzqBV7qqFUqIfHbHIw6WA", "").strip()
RAW_DATABASE_URL = os.environ.get("postgresql://neondb_owner:npg_PuVZMOa0fCj7@ep-royal-base-bdjnjofk-pooler.c-8.us-east-2.aws.neon.tech/neondb?sslmode=require&channel_binding=require", "").strip()
GIMY_DOMAIN = os.environ.get("GIMY_DOMAIN", "").strip().rstrip("/")

if RAW_DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = "postgresql://" + RAW_DATABASE_URL[len("postgres://") :]
else:
    DATABASE_URL = RAW_DATABASE_URL

USE_POSTGRES = bool(DATABASE_URL and HAS_PSYCOPG2)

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

# 各大連鎖影城線上訂票直達網址對照表
BOOKING_CHAIN_URLS = {
    "ezding": "https://www.ezding.com.tw/",
    "vieshow": "https://www.vscinemas.com.tw/vsTicketing/ticketing/ticket.aspx",
    "showtime": "https://www.showtimes.com.tw/",
    "ambassador": "https://www.ambassador.com.tw/",
    "skcinemas": "https://www.skcinemas.com/",
    "miramar": "https://www.miramarcinemas.tw/",
    "in89": "https://www.in89cinemax.com/",
    "atmovies": "https://www.atmovies.com.tw/showtime/",
}

# 台灣各地區影城與直接購票設定
TAIWAN_REGIONAL_TICKETING = [
    {
        "key": "taipei",
        "name": "台北市",
        "price_range": "一般廳全票約 NT$330 – 400（大巨蛋秀泰 / 松仁 MUVIE 約 NT$400）",
        "cinemas": [
            "信義威秀 / 松仁 MUVIE 威秀",
            "台北大巨蛋秀泰 / 今日秀泰",
            "美麗華大直影城（IMAX）",
            "西門國賓大戲院 / 長春國賓",
            "台北天母新光影城",
            "西門 in89 豪華影城",
        ],
        "tip": "點下方任一按鈕即直接進入該影城線上訂票系統，並自動複製片名。",
        "atmovies_url": "https://www.atmovies.com.tw/showtime/a02/",
        "chains": [
            {"id": "ezding", "name": "ez訂 跨影城直接購票"},
            {"id": "vieshow", "name": "威秀影城直接購票"},
            {"id": "showtime", "name": "秀泰影城直接購票"},
            {"id": "ambassador", "name": "國賓影城直接購票"},
            {"id": "skcinemas", "name": "新光影城直接購票"},
            {"id": "miramar", "name": "美麗華影城直接購票"},
        ],
    },
    {
        "key": "newtaipei",
        "name": "新北市",
        "price_range": "一般廳全票約 NT$310 – 350",
        "cinemas": [
            "板橋大遠百威秀（IMAX）",
            "中和環球威秀 / 林口三井威秀",
            "板橋秀泰 / 樹林秀泰 / 土城秀泰",
            "新莊晶冠國賓影城 / 淡水禮萊國賓",
        ],
        "tip": "板橋大遠百 IMAX 與林口三井 4DX 建議直接透過威秀或 ez訂 線上選位。",
        "atmovies_url": "https://www.atmovies.com.tw/showtime/a02/",
        "chains": [
            {"id": "ezding", "name": "ez訂 跨影城直接購票"},
            {"id": "vieshow", "name": "威秀影城直接購票"},
            {"id": "showtime", "name": "秀泰影城直接購票"},
            {"id": "ambassador", "name": "國賓影城直接購票"},
        ],
    },
    {
        "key": "taoyuan",
        "name": "桃園市",
        "price_range": "一般廳全票約 NT$300 – 340",
        "cinemas": [
            "桃園統領威秀影城",
            "桃園青埔新光影城（LUXE / 杜比影院）",
            "八德廣豐國賓影城",
            "中壢大江星橋國際影城",
            "桃園 in89 統領影城",
        ],
        "tip": "青埔新光影城支援 ez訂 跨平台選位與多家信用卡紅利折抵。",
        "atmovies_url": "https://www.atmovies.com.tw/showtime/a03/",
        "chains": [
            {"id": "ezding", "name": "ez訂 跨影城直接購票"},
            {"id": "skcinemas", "name": "新光影城直接購票"},
            {"id": "vieshow", "name": "威秀影城直接購票"},
            {"id": "ambassador", "name": "國賓影城直接購票"},
            {"id": "in89", "name": "in89 豪華影城購票"},
        ],
    },
    {
        "key": "hsinchu",
        "name": "新竹／苗栗",
        "price_range": "一般廳全票約 NT$300 – 330",
        "cinemas": [
            "新竹巨城威秀影城（IMAX）",
            "新竹大遠百威秀（Gold Class）",
            "竹北百老匯影城",
            "苗栗頭份尚順威秀影城",
        ],
        "tip": "巨城威秀假日場次熱門，建議直接進入威秀訂票系統劃位並取電子票 QR Code。",
        "atmovies_url": "https://www.atmovies.com.tw/showtime/a35/",
        "chains": [
            {"id": "vieshow", "name": "威秀影城直接購票"},
            {"id": "ezding", "name": "ez訂 跨影城直接購票"},
        ],
    },
    {
        "key": "taichung",
        "name": "台中市",
        "price_range": "一般廳全票約 NT$300 – 340",
        "cinemas": [
            "台中大遠百威秀（IMAX）",
            "台中老虎城威秀（Gold Class）",
            "台中站前秀泰 / 文心秀泰 / 麗寶秀泰",
            "台中中港新光影城",
            "台中豐原 in89 豪華影城",
        ],
        "tip": "支援威秀、秀泰、新光與 ez訂 線上即時選位，開演前掃碼即可快速進場。",
        "atmovies_url": "https://www.atmovies.com.tw/showtime/a04/",
        "chains": [
            {"id": "ezding", "name": "ez訂 跨影城直接購票"},
            {"id": "vieshow", "name": "威秀影城直接購票"},
            {"id": "showtime", "name": "秀泰影城直接購票"},
            {"id": "skcinemas", "name": "新光影城直接購票"},
            {"id": "in89", "name": "in89 豪華影城購票"},
        ],
    },
    {
        "key": "tainan",
        "name": "台南市",
        "price_range": "一般廳全票約 NT$290 – 320",
        "cinemas": [
            "台南南紡威秀（IMAX / Gold Class）",
            "台南大遠百威秀 / 台南 FOCUS 威秀",
            "台南仁德秀泰影城",
            "台南西門新光影城",
            "台南國賓影城",
        ],
        "tip": "台南五大連鎖影城皆支援線上劃位購票，點下方按鈕可直接選廳訂票。",
        "atmovies_url": "https://www.atmovies.com.tw/showtime/a06/",
        "chains": [
            {"id": "ezding", "name": "ez訂 跨影城直接購票"},
            {"id": "vieshow", "name": "威秀影城直接購票"},
            {"id": "ambassador", "name": "國賓影城直接購票"},
            {"id": "skcinemas", "name": "新光影城直接購票"},
            {"id": "showtime", "name": "秀泰影城直接購票"},
        ],
    },
    {
        "key": "kaohsiung",
        "name": "高雄市",
        "price_range": "一般廳全票約 NT$290 – 330",
        "cinemas": [
            "高雄大遠百威秀（IMAX / 4DX）",
            "高雄夢時代秀泰 / 岡山秀泰 / 台鋁秀泰",
            "高雄義大國賓 / 草衙道 SKM Park 國賓",
            "高雄大立 in89 豪華影城",
        ],
        "tip": "夢時代秀泰與大遠百威秀提供特殊巨幕與 4DX 影廳，可透過下方連結直接劃位。",
        "atmovies_url": "https://www.atmovies.com.tw/showtime/a07/",
        "chains": [
            {"id": "ezding", "name": "ez訂 跨影城直接購票"},
            {"id": "vieshow", "name": "威秀影城直接購票"},
            {"id": "showtime", "name": "秀泰影城直接購票"},
            {"id": "ambassador", "name": "國賓影城直接購票"},
            {"id": "in89", "name": "in89 豪華影城購票"},
        ],
    },
    {
        "key": "other",
        "name": "基隆／宜花東／屏東離島",
        "price_range": "一般廳全票約 NT$280 – 310",
        "cinemas": [
            "基隆秀泰影城",
            "宜蘭新月豪華影城 / 羅東日新戲院",
            "花蓮新天堂樂園威秀（IMAX）/ 花蓮秀泰",
            "台東秀泰影城",
            "屏東環球國賓影城 / 澎湖・金門 in89 影城",
        ],
        "tip": "可直接點選所在縣市對應影城訂票系統，或開啟全台地區場次表查詢。",
        "atmovies_url": "https://www.atmovies.com.tw/showtime/",
        "chains": [
            {"id": "showtime", "name": "秀泰影城直接購票"},
            {"id": "vieshow", "name": "威秀影城直接購票"},
            {"id": "ambassador", "name": "國賓影城直接購票"},
            {"id": "in89", "name": "in89 豪華影城購票"},
            {"id": "atmovies", "name": "開眼全台場次表"},
        ],
    },
]


# ==========================================
# 2. 雙引擎資料庫層（PostgreSQL 雲端永久庫 / SQLite 自動備援）
# ==========================================
def get_db_connection():
    if USE_POSTGRES:
        return psycopg2.connect(DATABASE_URL)
    return sqlite3.connect(DB_PATH)


def sql_adapt(query: str) -> str:
    return query.replace("?", "%s") if USE_POSTGRES else query


def db_fetchall(query: str, params=()):
    conn = get_db_connection()
    c = conn.cursor()
    c.execute(sql_adapt(query), params)
    rows = c.fetchall()
    conn.close()
    return rows


def db_fetchone(query: str, params=()):
    conn = get_db_connection()
    c = conn.cursor()
    c.execute(sql_adapt(query), params)
    row = c.fetchone()
    conn.close()
    return row


def db_execute(query: str, params=()):
    conn = get_db_connection()
    c = conn.cursor()
    c.execute(sql_adapt(query), params)
    conn.commit()
    conn.close()


def init_db():
    conn = get_db_connection()
    c = conn.cursor()
    if USE_POSTGRES:
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS search_history (
                id SERIAL PRIMARY KEY,
                query TEXT NOT NULL,
                searched_at TEXT NOT NULL
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS review_cache (
                id SERIAL PRIMARY KEY,
                movie_title TEXT NOT NULL,
                source TEXT NOT NULL,
                title TEXT NOT NULL,
                snippet TEXT,
                url TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS movie_views (
                movie_id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                poster_path TEXT DEFAULT '',
                views INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS external_metrics_cache (
                movie_id INTEGER PRIMARY KEY,
                imdb_rating TEXT DEFAULT '',
                imdb_votes TEXT DEFAULT '',
                yt_views TEXT DEFAULT '',
                yt_likes TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS tfai_box_office (
                norm_title TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                weekly_tickets BIGINT DEFAULT 0,
                total_tickets BIGINT DEFAULT 0,
                total_box_office_twd BIGINT DEFAULT 0,
                updated_at TEXT NOT NULL
            )
            """
        )
    else:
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
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS movie_views (
                movie_id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                poster_path TEXT DEFAULT '',
                views INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            )
            """
        )
        try:
            c.execute("ALTER TABLE movie_views ADD COLUMN poster_path TEXT DEFAULT ''")
        except sqlite3.OperationalError:
            pass
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS external_metrics_cache (
                movie_id INTEGER PRIMARY KEY,
                imdb_rating TEXT DEFAULT '',
                imdb_votes TEXT DEFAULT '',
                yt_views TEXT DEFAULT '',
                yt_likes TEXT DEFAULT '',
                updated_at TEXT NOT NULL
            )
            """
        )
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS tfai_box_office (
                norm_title TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                weekly_tickets INTEGER DEFAULT 0,
                total_tickets INTEGER DEFAULT 0,
                total_box_office_twd INTEGER DEFAULT 0,
                updated_at TEXT NOT NULL
            )
            """
        )
    conn.commit()
    conn.close()


def record_movie_view(movie_id: int, title: str, poster_path: str = "") -> int:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    row = db_fetchone("SELECT views, poster_path FROM movie_views WHERE movie_id = ?", (movie_id,))
    if row:
        new_views = int(row[0]) + 1
        final_poster = poster_path or (row[1] or "")
        db_execute(
            "UPDATE movie_views SET title = ?, poster_path = ?, views = ?, updated_at = ? WHERE movie_id = ?",
            (title, final_poster, new_views, now_str, movie_id),
        )
    else:
        new_views = 1
        db_execute(
            "INSERT INTO movie_views (movie_id, title, poster_path, views, updated_at) VALUES (?, ?, ?, ?, ?)",
            (movie_id, title, poster_path or "", new_views, now_str),
        )
    return new_views


def get_top_viewed_movies(limit: int = 10):
    raw_rows = db_fetchall(
        "SELECT movie_id, title, poster_path, views FROM movie_views ORDER BY views DESC, updated_at DESC LIMIT ?",
        (limit,),
    )
    rows = []
    for r in raw_rows:
        p_path = r[2] or ""
        rows.append(
            {
                "id": r[0],
                "title": r[1],
                "poster": f"{IMG_BASE}{p_path}" if p_path else "",
                "views": r[3],
            }
        )
    return rows


def save_search_history(query: str):
    if not query or not query.strip():
        return
    clean_q = query.strip()
    db_execute("DELETE FROM search_history WHERE query = ?", (clean_q,))
    db_execute(
        "INSERT INTO search_history (query, searched_at) VALUES (?, ?)",
        (clean_q, datetime.now().strftime("%Y-%m-%d %H:%M")),
    )


def get_recent_searches(limit: int = 8):
    rows = db_fetchall("SELECT query FROM search_history ORDER BY id DESC LIMIT ?", (limit,))
    return [r[0] for r in rows]


# ==========================================
# 3. 國家電影及視聽文化中心（TFAI）台灣真實院線購票人次與票房模組
# ==========================================
def normalize_movie_title(text: str) -> str:
    return re.sub(r"[\s:：\-－・·!！?？「」『』（）()、,，.。]+", "", text or "").lower()


def parse_int_safe(val_str: str) -> int:
    digits = re.sub(r"[^\d]", "", str(val_str or ""))
    return int(digits) if digits else 0


def sync_tfai_box_office():
    """從國家電影及視聽文化中心（boxofficetw.tfai.org.tw）擷取台灣真實院線購票人次與票房並快取"""
    latest = db_fetchone("SELECT updated_at FROM tfai_box_office LIMIT 1")
    if latest and latest[0]:
        try:
            last_dt = datetime.strptime(latest[0], "%Y-%m-%d %H:%M")
            if datetime.now() - last_dt < timedelta(hours=12):
                return
        except ValueError:
            pass

    target_urls = [
        "https://boxofficetw.tfai.org.tw/stat/qbd",
        "https://boxofficetw.tfai.org.tw/",
    ]
    parsed_items = []
    for url in target_urls:
        try:
            resp = requests.get(url, headers=HEADERS, timeout=6)
            resp.encoding = "utf-8"
            if resp.status_code != 200:
                continue
            soup = BeautifulSoup(resp.text, "html.parser")
            for tr in soup.select("table tr"):
                cells = [re.sub(r"\s+", " ", td.get_text(strip=True)) for td in tr.select("td")]
                if len(cells) < 5:
                    continue
                title_idx = None
                for idx, cell in enumerate(cells[:4]):
                    if cell and not cell.isdigit() and len(cell) >= 2 and not cell.isascii():
                        title_idx = idx
                        break
                if title_idx is None:
                    continue
                movie_name = cells[title_idx]
                numeric_vals = [parse_int_safe(c) for c in cells[title_idx + 1 :] if parse_int_safe(c) > 0]
                if len(numeric_vals) >= 2:
                    if len(numeric_vals) >= 4:
                        weekly_tickets = numeric_vals[0]
                        total_tickets = numeric_vals[2]
                        total_box_office = numeric_vals[3]
                    else:
                        weekly_tickets = numeric_vals[0]
                        total_tickets = numeric_vals[0]
                        total_box_office = numeric_vals[-1]

                    if total_box_office < total_tickets:
                        total_tickets, total_box_office = total_box_office, total_tickets

                    parsed_items.append(
                        {
                            "norm_title": normalize_movie_title(movie_name),
                            "title": movie_name,
                            "weekly_tickets": weekly_tickets,
                            "total_tickets": total_tickets,
                            "total_box_office_twd": total_box_office,
                        }
                    )
            if parsed_items:
                break
        except Exception:
            continue

    if parsed_items:
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
        db_execute("DELETE FROM tfai_box_office")
        for item in parsed_items:
            if not item["norm_title"]:
                continue
            db_execute(
                """
                INSERT INTO tfai_box_office
                (norm_title, title, weekly_tickets, total_tickets, total_box_office_twd, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    item["norm_title"],
                    item["title"],
                    item["weekly_tickets"],
                    item["total_tickets"],
                    item["total_box_office_twd"],
                    now_str,
                ),
            )


def get_tfai_lookup_map():
    """取得台灣真實購票人次快速對照表（供首頁與院線榜海報卡直接顯示）"""
    sync_tfai_box_office()
    rows = db_fetchall("SELECT norm_title, total_tickets FROM tfai_box_office")
    lookup = {}
    for r in rows:
        nt = r[0]
        tickets = int(r[1] or 0)
        if not nt or tickets <= 0:
            continue
        if tickets >= 10000:
            lookup[nt] = f"購票 {tickets / 10000:.1f}萬人次"
        else:
            lookup[nt] = f"購票 {tickets:,}人次"
    return lookup


def get_tfai_movie_stats(movie_title: str):
    """查詢該片於台灣國家電影及視聽文化中心的真實購票人次與累計票房"""
    sync_tfai_box_office()
    nt = normalize_movie_title(movie_title)
    if not nt:
        return None

    row = db_fetchone(
        "SELECT title, weekly_tickets, total_tickets, total_box_office_twd, updated_at FROM tfai_box_office WHERE norm_title = ?",
        (nt,),
    )
    if not row:
        all_rows = db_fetchall(
            "SELECT norm_title, title, weekly_tickets, total_tickets, total_box_office_twd, updated_at FROM tfai_box_office"
        )
        for r in all_rows:
            if r[0] and (nt in r[0] or r[0] in nt):
                row = (r[1], r[2], r[3], r[4], r[5])
                break

    if not row:
        return None

    total_tickets = int(row[2] or 0)
    total_twd = int(row[3] or 0)
    if total_tickets >= 10000:
        tickets_str = f"{total_tickets / 10000:.2f} 萬人次（{total_tickets:,} 張票）"
    else:
        tickets_str = f"{total_tickets:,} 人次"

    if total_twd >= 100_000_000:
        twd_str = f"NT${total_twd / 100_000_000:.2f} 億元"
    elif total_twd >= 10_000:
        twd_str = f"NT${total_twd / 10_000:,.1f} 萬元"
    else:
        twd_str = f"NT${total_twd:,}"

    return {
        "matched_title": row[0],
        "tickets_str": tickets_str,
        "box_office_twd_str": twd_str,
        "updated_at": row[4],
    }


# ==========================================
# 4. IMDb（OMDb API）與 YouTube 官方預告片真實觀看次數模組
# ==========================================
def format_cn_views(count_val: int) -> str:
    if count_val >= 100_000_000:
        return f"{count_val / 100_000_000:.2f} 億"
    if count_val >= 10_000:
        return f"{count_val / 10_000:.1f} 萬"
    return f"{count_val:,}"


def get_external_audience_metrics(movie_id: int, imdb_id: str, trailer_key: str):
    """取得 IMDb 全球評分人數（OMDb API）與 YouTube 官方預告片真實觀看次數"""
    cached = db_fetchone(
        "SELECT imdb_rating, imdb_votes, yt_views, yt_likes, updated_at FROM external_metrics_cache WHERE movie_id = ?",
        (movie_id,),
    )
    if cached and cached[4]:
        try:
            last_dt = datetime.strptime(cached[4], "%Y-%m-%d %H:%M")
            if datetime.now() - last_dt < timedelta(hours=24):
                has_needed_imdb = (not OMDB_API_KEY) or bool(cached[1])
                has_needed_yt = (not YOUTUBE_API_KEY) or (not trailer_key) or bool(cached[2])
                if has_needed_imdb and has_needed_yt:
                    return {
                        "imdb_rating": cached[0] or "",
                        "imdb_votes": cached[1] or "",
                        "yt_views": cached[2] or "",
                        "yt_likes": cached[3] or "",
                    }
        except ValueError:
            pass

    imdb_rating = cached[0] if cached else ""
    imdb_votes = cached[1] if cached else ""
    yt_views = cached[2] if cached else ""
    yt_likes = cached[3] if cached else ""

    if OMDB_API_KEY and imdb_id and not imdb_votes:
        try:
            resp = requests.get(
                "https://www.omdbapi.com/",
                params={"i": imdb_id, "apikey": OMDB_API_KEY},
                timeout=5,
            )
            if resp.status_code == 200:
                odata = resp.json()
                raw_rating = odata.get("imdbRating", "")
                raw_votes = odata.get("imdbVotes", "")
                if raw_rating and raw_rating != "N/A":
                    imdb_rating = raw_rating
                if raw_votes and raw_votes != "N/A":
                    votes_int = parse_int_safe(raw_votes)
                    if votes_int > 0:
                        imdb_votes = f"{format_cn_views(votes_int)}人（{votes_int:,}）"
        except Exception:
            pass

    if YOUTUBE_API_KEY and trailer_key and not yt_views:
        try:
            resp = requests.get(
                "https://www.googleapis.com/youtube/v3/videos",
                params={"part": "statistics", "id": trailer_key, "key": YOUTUBE_API_KEY},
                timeout=5,
            )
            if resp.status_code == 200:
                items = resp.json().get("items", [])
                if items:
                    stats = items[0].get("statistics", {})
                    v_int = parse_int_safe(stats.get("viewCount", "0"))
                    l_int = parse_int_safe(stats.get("likeCount", "0"))
                    if v_int > 0:
                        yt_views = f"{format_cn_views(v_int)}次觀看（{v_int:,}）"
                    if l_int > 0:
                        yt_likes = f"{format_cn_views(l_int)}讚"
        except Exception:
            pass

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    if cached:
        db_execute(
            """
            UPDATE external_metrics_cache
            SET imdb_rating = ?, imdb_votes = ?, yt_views = ?, yt_likes = ?, updated_at = ?
            WHERE movie_id = ?
            """,
            (imdb_rating, imdb_votes, yt_views, yt_likes, now_str, movie_id),
        )
    else:
        db_execute(
            """
            INSERT INTO external_metrics_cache (movie_id, imdb_rating, imdb_votes, yt_views, yt_likes, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (movie_id, imdb_rating, imdb_votes, yt_views, yt_likes, now_str),
        )

    return {
        "imdb_rating": imdb_rating,
        "imdb_votes": imdb_votes,
        "yt_views": yt_views,
        "yt_likes": yt_likes,
    }


# ==========================================
# 5. 台灣電影網站爬蟲模組（開眼 / 電影神搜 / 雀雀看電影）
# ==========================================
def crawl_atmovies_now_playing():
    urls = [
        "https://www.atmovies.com.tw/movie/now/",
        "http://www.atmovies.com.tw/movie/now/",
    ]
    ignore_words = {"時刻表", "預告片", "劇照", "更多", "首頁", "排行", "本週新片", "即將上映", "二輪電影"}
    titles = []
    title_links = {}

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
                href = a.get("href", "").strip()
                if (
                    name
                    and 2 <= len(name) <= 30
                    and name not in ignore_words
                    and not name.isascii()
                    and name not in titles
                ):
                    titles.append(name)
                    if href.startswith("/movie/"):
                        title_links[name] = f"https://www.atmovies.com.tw{href}"
                    elif href.startswith("http"):
                        title_links[name] = href
                if len(titles) >= 24:
                    break
            if titles:
                return titles, "開眼電影網（@movies）即時爬蟲", title_links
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

    return titles, "台灣院線現正熱映（雲端主機跨境自動備援）", title_links


def get_theater_showcase_data():
    titles, theater_source, _ = crawl_atmovies_now_playing()
    tfai_map = get_tfai_lookup_map()

    raw_p1 = tmdb_get("/movie/now_playing", {"region": "TW", "page": 1}).get("results", [])
    raw_p2 = tmdb_get("/movie/now_playing", {"region": "TW", "page": 2}).get("results", [])
    tw_pool = format_movies(raw_p1 + raw_p2, only_released=True, is_theater=True, tfai_map=tfai_map)

    pool_by_norm = {normalize_movie_title(m["title"]): m for m in tw_pool}
    matched_movies = []
    seen_ids = set()
    unmatched_titles = []

    for raw_t in titles:
        nt = normalize_movie_title(raw_t)
        found = pool_by_norm.get(nt)
        if not found and nt:
            for cand in tw_pool:
                cn = normalize_movie_title(cand["title"])
                if cn and (nt in cn or cn in nt):
                    found = cand
                    break

        if not found and len(matched_movies) < 16:
            s_raw = tmdb_get(
                "/search/movie", {"query": raw_t, "include_adult": "false"}
            ).get("results", [])
            s_list = format_movies(s_raw, only_released=False, is_theater=True, tfai_map=tfai_map)
            if s_list:
                found = s_list[0]

        if found:
            if found["id"] not in seen_ids:
                seen_ids.add(found["id"])
                found["is_theater"] = True
                matched_movies.append(found)
        else:
            unmatched_titles.append(raw_t)

    for cand in tw_pool:
        if len(matched_movies) >= 18:
            break
        if cand["id"] not in seen_ids:
            seen_ids.add(cand["id"])
            cand["is_theater"] = True
            matched_movies.append(cand)

    theater_hero = matched_movies[0] if matched_movies else None
    return theater_hero, matched_movies, theater_source, unmatched_titles


def crawl_agentm_reviews(movie_title: str):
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
    cached = db_fetchall(
        "SELECT source, title, snippet, url FROM review_cache WHERE movie_title = ?",
        (movie_title,),
    )
    if cached:
        return [
            {"source": r[0], "title": r[1], "snippet": r[2], "url": r[3]}
            for r in cached
        ]

    crawled = crawl_agentm_reviews(movie_title) + crawl_cheercuu_reviews(movie_title)
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    for item in crawled:
        db_execute(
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
    return crawled


# ==========================================
# 6. TMDB API 資料擷取與格式化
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


def format_watcher_count(vote_count: int) -> str:
    if vote_count >= 10000:
        return f"{vote_count / 10000:.1f}萬人評價"
    if vote_count > 0:
        return f"{vote_count:,}人評價"
    return "新片熱映中"


def format_box_office_usd(amount: int) -> str:
    if not amount or amount <= 0:
        return "統計更新中"
    ntd_billion = (amount * 32) / 100_000_000
    if amount >= 100_000_000:
        usd_str = f"US${amount / 100_000_000:.2f} 億"
    elif amount >= 10_000:
        usd_str = f"US${amount / 10_000:,.0f} 萬"
    else:
        usd_str = f"US${amount:,}"

    if ntd_billion >= 1:
        return f"{usd_str}（約 NT${ntd_billion:.1f} 億元）"
    ntd_million = (amount * 32) / 10_000
    return f"{usd_str}（約 NT${ntd_million:,.0f} 萬元）"


def match_tfai_label(title: str, tfai_map: dict) -> str:
    if not tfai_map or not title:
        return ""
    nt = normalize_movie_title(title)
    if not nt:
        return ""
    if nt in tfai_map:
        return tfai_map[nt]
    for k, label in tfai_map.items():
        if k and (nt in k or k in nt):
            return label
    return ""


def format_movies(raw_list, only_released=True, is_theater=False, tfai_map=None):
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
        title = m.get("title") or m.get("original_title", "未命名電影")
        vote_count = int(m.get("vote_count") or 0)
        tfai_label = match_tfai_label(title, tfai_map) if tfai_map else ""
        cleaned.append(
            {
                "id": mid,
                "title": title,
                "overview": m.get("overview")
                or "暫無中文劇情簡介，點擊查看詳細影評與串流資訊。",
                "poster": f"{IMG_BASE}{poster}",
                "backdrop": (
                    f"{BACKDROP_BASE}{m['backdrop_path']}"
                    if m.get("backdrop_path")
                    else f"{IMG_BASE}{poster}"
                ),
                "rating": round(float(m.get("vote_average", 0)), 1),
                "vote_count": vote_count,
                "watchers_label": format_watcher_count(vote_count),
                "tfai_tickets_label": tfai_label,
                "release_date": rel_date or "上映日期未知",
                "year": rel_date[:4] if len(rel_date) >= 4 else "",
                "is_theater": is_theater,
            }
        )
    return cleaned


def get_genres():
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
    tfai_map = get_tfai_lookup_map()

    now_playing_raw = tmdb_get(
        "/movie/now_playing", {"region": "TW", "page": 1}
    ).get("results", [])
    now_playing = format_movies(now_playing_raw, only_released=True, is_theater=True, tfai_map=tfai_map)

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
    streaming_movies = format_movies(streaming_raw, only_released=True, is_theater=False, tfai_map=tfai_map)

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
    top_rated = format_movies(top_rated_raw, only_released=True, is_theater=False, tfai_map=tfai_map)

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
                "subtitle": "點擊海報下「立即購票」可直接進入線上訂票選位",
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
# 7. Netflix 風格深色響應式前端介面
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
      background: rgba(255,255,255,0.08);
      color: #e5e5e5;
      border: 1px solid rgba(255,255,255,0.12);
      transition: all 0.2s;
      cursor: pointer;
    }
    .genre-pill.active, .genre-pill:hover {
      background: var(--accent-red);
      color: #fff;
      border-color: var(--accent-red);
    }

    /* 主視覺焦點橫幅 */
    .hero-banner {
      position: relative;
      margin: 6px 16px 22px;
      border-radius: 18px;
      overflow: hidden;
      min-height: 360px;
      display: flex;
      align-items: flex-end;
      background-size: cover;
      background-position: center;
      box-shadow: 0 14px 35px rgba(0,0,0,0.75);
      border: 1px solid rgba(255,255,255,0.12);
    }
    .hero-overlay {
      width: 100%;
      padding: 80px 20px 22px;
      background: linear-gradient(180deg, rgba(10,10,10,0.05) 0%, rgba(10,10,10,0.78) 55%, rgba(10,10,10,0.98) 100%);
    }
    .hero-tag {
      display: inline-block;
      background: rgba(229, 9, 20, 0.9);
      color: #fff;
      font-size: 0.75rem;
      font-weight: 700;
      padding: 4px 10px;
      border-radius: 6px;
      margin-bottom: 8px;
      letter-spacing: 0.5px;
    }
    .hero-title {
      font-size: 1.65rem;
      font-weight: 800;
      margin-bottom: 6px;
      line-height: 1.25;
    }
    .hero-overview {
      font-size: 0.86rem;
      color: #d4d4d4;
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      overflow: hidden;
      margin-bottom: 14px;
    }
    .btn-netflix {
      background-color: var(--accent-red);
      color: #fff;
      font-weight: 700;
      border: none;
      border-radius: 8px;
      padding: 9px 18px;
      font-size: 0.9rem;
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }
    .btn-netflix:hover { background-color: #f40612; color: #fff; }
    .btn-ticket {
      background: linear-gradient(135deg, #f59e0b 0%, #d97706 100%);
      color: #111111;
      font-weight: 800;
      border: none;
      border-radius: 8px;
      padding: 9px 16px;
      font-size: 0.9rem;
      display: inline-flex;
      align-items: center;
      gap: 6px;
    }
    .btn-ticket:hover { background: linear-gradient(135deg, #fbbf24 0%, #f59e0b 100%); color: #000; }

    /* Netflix 橫向滑動海報牆 */
    .row-section { margin-bottom: 26px; }
    .row-header { padding: 0 16px; margin-bottom: 10px; }
    .row-title { font-size: 1.15rem; font-weight: 800; margin: 0; }
    .row-subtitle { font-size: 0.78rem; color: var(--text-muted); margin: 2px 0 0; }
    .carousel-row {
      display: flex;
      align-items: flex-start;
      gap: 12px;
      overflow-x: auto;
      padding: 4px 16px 10px;
      scroll-snap-type: x mandatory;
      scrollbar-width: none;
      -webkit-overflow-scrolling: touch;
    }
    .carousel-row::-webkit-scrollbar { display: none; }
    .poster-card {
      flex: 0 0 132px;
      width: 132px;
      min-width: 132px;
      max-width: 132px;
      scroll-snap-align: start;
      transition: transform 0.2s ease;
    }
    .poster-card:active { transform: scale(0.97); }
    .poster-wrap {
      position: relative;
      width: 132px;
      height: 198px;
      border-radius: 10px;
      overflow: hidden;
      background: #1f1f1f;
      border: 1px solid rgba(255,255,255,0.08);
    }
    .poster-wrap img {
      width: 100%;
      height: 100%;
      object-fit: cover;
      object-position: center;
      display: block;
    }
    .rating-pill {
      position: absolute;
      bottom: 6px;
      left: 6px;
      background: rgba(0, 0, 0, 0.78);
      backdrop-filter: blur(6px);
      color: #fbbf24;
      font-size: 0.72rem;
      font-weight: 700;
      padding: 2px 7px;
      border-radius: 5px;
    }
    .rank-pill {
      position: absolute;
      top: 6px;
      left: 6px;
      background: rgba(229, 9, 20, 0.9);
      color: #fff;
      font-size: 0.68rem;
      font-weight: 800;
      padding: 2px 7px;
      border-radius: 5px;
    }
    .movie-name {
      font-size: 0.84rem;
      font-weight: 600;
      margin-top: 6px;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      color: #f5f5f5;
    }
    .movie-meta {
      font-size: 0.72rem;
      color: var(--text-muted);
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      margin-top: 1px;
    }
    .movie-meta.tw-ticket {
      color: #fbbf24;
      font-weight: 600;
    }
    .btn-card-book {
      display: block;
      width: 100%;
      text-align: center;
      margin-top: 6px;
      padding: 4px 0;
      border-radius: 6px;
      font-size: 0.74rem;
      font-weight: 800;
      background: rgba(245, 158, 11, 0.18);
      color: #fbbf24;
      border: 1px solid rgba(245, 158, 11, 0.5);
    }
    .btn-card-book:hover {
      background: #f59e0b;
      color: #111;
    }

    /* 搜尋 / 分類 / 展開網格排列 */
    .movie-grid {
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(135px, 1fr));
      gap: 14px;
      padding: 0 16px;
    }
    .movie-grid .poster-card {
      flex: unset;
      width: 100%;
      min-width: 0;
      max-width: none;
    }
    .movie-grid .poster-wrap {
      width: 100%;
      height: auto;
      aspect-ratio: 2 / 3;
    }

    /* 電影詳情頁卡片與 16:9 預告片容器 */
    .detail-box {
      background: var(--bg-card);
      border: 1px solid rgba(255,255,255,0.09);
      border-radius: 14px;
      padding: 16px;
      margin: 0 16px 16px;
    }
    .ticket-box {
      background: linear-gradient(145deg, rgba(245, 158, 11, 0.14) 0%, rgba(22, 22, 22, 0.98) 65%);
      border: 1px solid rgba(245, 158, 11, 0.42);
    }
    .trailer-container {
      position: relative;
      width: 100%;
      padding-bottom: 56.25%;
      height: 0;
      border-radius: 10px;
      overflow: hidden;
      background: #000;
      border: 1px solid rgba(255,255,255,0.1);
    }
    .trailer-container iframe {
      position: absolute;
      top: 0;
      left: 0;
      width: 100%;
      height: 100%;
      border: 0;
    }
    .stat-badge {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      background: rgba(255,255,255,0.08);
      border: 1px solid rgba(255,255,255,0.14);
      border-radius: 8px;
      padding: 4px 10px;
      font-size: 0.78rem;
      font-weight: 600;
      color: #e5e5e5;
    }
    .metrics-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(155px, 1fr));
      gap: 10px;
    }
    .metric-card {
      background: rgba(255,255,255,0.04);
      border: 1px solid rgba(255,255,255,0.08);
      border-radius: 10px;
      padding: 11px 12px;
    }
    .metric-card.highlight-tw {
      border-color: rgba(245, 158, 11, 0.45);
      background: rgba(245, 158, 11, 0.08);
    }
    .metric-card.highlight-imdb {
      border-color: rgba(250, 204, 21, 0.35);
    }
    .metric-card.highlight-yt {
      border-color: rgba(239, 68, 68, 0.35);
    }
    .finance-label {
      font-size: 0.73rem;
      color: var(--text-muted);
      margin-bottom: 3px;
    }
    .finance-val {
      font-size: 0.88rem;
      font-weight: 700;
      color: #fbbf24;
    }
    .finance-sub {
      font-size: 0.69rem;
      color: #888;
      margin-top: 2px;
    }
    .provider-chip {
      display: inline-flex;
      align-items: center;
      gap: 8px;
      background: rgba(255,255,255,0.07);
      border: 1px solid rgba(255,255,255,0.12);
      border-radius: 10px;
      padding: 6px 12px;
      margin: 4px 6px 4px 0;
      font-size: 0.84rem;
      font-weight: 600;
    }
    .provider-chip:hover {
      background: rgba(229, 9, 20, 0.22);
      border-color: var(--accent-red);
      color: #fff;
    }
    .provider-chip img {
      width: 24px;
      height: 24px;
      border-radius: 6px;
    }
    .region-tabs {
      display: flex;
      gap: 6px;
      overflow-x: auto;
      padding-bottom: 8px;
      scrollbar-width: none;
      -webkit-overflow-scrolling: touch;
    }
    .region-tabs::-webkit-scrollbar { display: none; }
    .region-btn {
      flex: 0 0 auto;
      background: rgba(255,255,255,0.07);
      color: #e5e5e5;
      border: 1px solid rgba(255,255,255,0.14);
      border-radius: 999px;
      padding: 5px 12px;
      font-size: 0.8rem;
      font-weight: 600;
      cursor: pointer;
    }
    .region-btn.active {
      background: #f59e0b;
      color: #111;
      border-color: #f59e0b;
      font-weight: 800;
    }
    .review-card {
      background: rgba(255,255,255,0.04);
      border-left: 3px solid var(--accent-red);
      border-radius: 8px;
      padding: 12px;
      margin-bottom: 10px;
    }
    .review-card.global { border-left-color: #38bdf8; }

    /* 自動複製片名提示條 */
    .copy-toast {
      position: fixed;
      top: 66px;
      left: 50%;
      transform: translateX(-50%);
      z-index: 2000;
      background: rgba(245, 158, 11, 0.96);
      color: #111;
      font-weight: 800;
      font-size: 0.82rem;
      padding: 8px 16px;
      border-radius: 999px;
      box-shadow: 0 8px 24px rgba(0,0,0,0.65);
      display: none;
      white-space: nowrap;
    }

    /* 底部懸浮毛玻璃導覽列 */
    .bottom-nav {
      position: fixed;
      bottom: 12px;
      left: 16px;
      right: 16px;
      z-index: 1050;
      background: rgba(24, 24, 27, 0.78);
      backdrop-filter: blur(18px);
      -webkit-backdrop-filter: blur(18px);
      border: 1px solid rgba(255,255,255,0.14);
      border-radius: 999px;
      display: flex;
      justify-content: space-around;
      padding: 10px 8px;
      box-shadow: 0 10px 30px rgba(0,0,0,0.65);
    }
    .nav-item-btn {
      display: flex;
      flex-direction: column;
      align-items: center;
      font-size: 0.74rem;
      font-weight: 600;
      color: #a3a3a3;
      gap: 2px;
    }
    .nav-item-btn.active { color: #ffffff; }
    .nav-item-btn span.icon { font-size: 1.1rem; }
  </style>
</head>
<body>

  <div id="copyToast" class="copy-toast"></div>

  <!-- 頂部搜尋與品牌列 -->
  <header class="top-header">
    <div class="d-flex align-items-center gap-2">
      <a href="/" class="brand-logo">CINEPULSE</a>
      <form action="/" method="get" class="flex-grow-1">
        <input
          id="topSearchInput"
          type="text"
          name="q"
          class="search-box"
          value="{{ query }}"
          placeholder="搜尋片名（如：復仇者聯盟、沙丘）..."
        >
      </form>
    </div>
  </header>

  {% if api_key_missing %}
  <div class="alert alert-danger mx-3 mt-3" role="alert">
    <strong>尚未設定 TMDB API Key：</strong>請在 Render 的 <code>Environment Variables</code> 設定 <code>TMDB_API_KEY</code>。
  </div>
  {% endif %}

  <!-- 類型橫向膠囊列（全繁體中文） -->
  {% if page != 'detail' %}
  <div class="genre-bar">
    <a href="/" class="genre-pill {% if not selected_genre and page == 'home' %}active{% endif %}">全部推薦</a>
    {% for g in genres %}
      <a href="/?genre={{ g.id }}" class="genre-pill {% if selected_genre == g.id %}active{% endif %}">
        {{ g.name }}
      </a>
    {% endfor %}
  </div>
  {% endif %}

  <!-- ==================== 1. 首頁模式 ==================== -->
  {% if page == 'home' %}
    {% if hero %}
    <section class="hero-banner" style="background-image: url('{{ hero.backdrop }}');">
      <div class="hero-overlay">
        <span class="hero-tag">
          院線熱映焦點 • {{ hero.release_date }} • {% if hero.tfai_tickets_label %}🇹🇼 {{ hero.tfai_tickets_label }}{% else %}{{ hero.watchers_label }}{% endif %}
        </span>
        <h1 class="hero-title">{{ hero.title }}</h1>
        <p class="hero-overview">{{ hero.overview }}</p>
        <div class="d-flex flex-wrap gap-2">
          <a
            href="/book/{{ hero.id }}?chain=ezding&title={{ hero.title }}"
            target="_blank"
            rel="noopener"
            data-title="{{ hero.title }}"
            onclick="copyMovieTitle(this.dataset.title)"
            class="btn-ticket"
          >
            🎟️ 立即線上購票 ↗
          </a>
          <a href="/movie/{{ hero.id }}" class="btn-netflix">
            ▶ 購票人次、預告與影評
          </a>
        </div>
      </div>
    </section>
    {% endif %}

    {% for sec in sections %}
    <section class="row-section">
      <div class="row-header">
        <h2 class="row-title">{{ sec.title }}</h2>
        <p class="row-subtitle">{{ sec.subtitle }}</p>
      </div>
      <div class="carousel-row">
        {% for m in sec.movies %}
        <div class="poster-card">
          <a href="/movie/{{ m.id }}">
            <div class="poster-wrap">
              <img src="{{ m.poster }}" alt="{{ m.title }}" loading="lazy">
              <span class="rating-pill">★ {{ m.rating }}</span>
            </div>
            <div class="movie-name">{{ m.title }}</div>
            {% if m.tfai_tickets_label %}
              <div class="movie-meta tw-ticket">🇹🇼 {{ m.tfai_tickets_label }}</div>
            {% else %}
              <div class="movie-meta">{{ m.year or m.release_date }} • 👥 {{ m.watchers_label }}</div>
            {% endif %}
          </a>
          {% if m.is_theater %}
          <a
            href="/book/{{ m.id }}?chain=ezding&title={{ m.title }}"
            target="_blank"
            rel="noopener"
            data-title="{{ m.title }}"
            onclick="copyMovieTitle(this.dataset.title)"
            class="btn-card-book"
          >
            🎟️ 立即購票 ↗
          </a>
          {% endif %}
        </div>
        {% endfor %}
      </div>
    </section>
    {% endfor %}

  <!-- ==================== 2. 搜尋與類型篩選結果 ==================== -->
  {% elif page in ['search', 'genre'] %}
    <div class="px-3 mb-3 mt-1">
      <h2 class="row-title">
        {% if page == 'search' %}「{{ query }}」搜尋結果{% else %}{{ selected_genre_name }}電影精選{% endif %}
      </h2>
      <p class="row-subtitle">共找到 {{ grid_movies|length }} 部相關作品</p>
    </div>

    {% if grid_movies %}
    <div class="movie-grid">
      {% for m in grid_movies %}
      <a href="/movie/{{ m.id }}" class="poster-card">
        <div class="poster-wrap">
          <img src="{{ m.poster }}" alt="{{ m.title }}" loading="lazy">
          <span class="rating-pill">★ {{ m.rating }}</span>
        </div>
        <div class="movie-name">{{ m.title }}</div>
        {% if m.tfai_tickets_label %}
          <div class="movie-meta tw-ticket">🇹🇼 {{ m.tfai_tickets_label }}</div>
        {% else %}
          <div class="movie-meta">{{ m.year or m.release_date }} • 👥 {{ m.watchers_label }}</div>
        {% endif %}
      </a>
      {% endfor %}
    </div>
    {% else %}
    <div class="detail-box text-center text-secondary py-5">
      找不到符合條件的電影，請嘗試輸入其他關鍵字。
    </div>
    {% endif %}

  <!-- ==================== 3. 開眼院線即時榜（同首頁海報牆風格） ==================== -->
  {% elif page == 'theaters' %}
    {% if theater_hero %}
    <section class="hero-banner" style="background-image: url('{{ theater_hero.backdrop }}');">
      <div class="hero-overlay">
        <span class="hero-tag">
          開眼院線即時榜首 • {{ theater_hero.release_date }} • {% if theater_hero.tfai_tickets_label %}🇹🇼 {{ theater_hero.tfai_tickets_label }}{% else %}{{ theater_hero.watchers_label }}{% endif %}
        </span>
        <h1 class="hero-title">{{ theater_hero.title }}</h1>
        <p class="hero-overview">{{ theater_hero.overview }}</p>
        <div class="d-flex flex-wrap gap-2">
          <a
            href="/book/{{ theater_hero.id }}?chain=ezding&title={{ theater_hero.title }}"
            target="_blank"
            rel="noopener"
            data-title="{{ theater_hero.title }}"
            onclick="copyMovieTitle(this.dataset.title)"
            class="btn-ticket"
          >
            🎟️ 立即線上購票 ↗
          </a>
          <a href="/movie/{{ theater_hero.id }}" class="btn-netflix">
            ▶ 台灣購票人次、預告與票房
          </a>
        </div>
      </div>
    </section>
    {% endif %}

    <section class="row-section">
      <div class="row-header d-flex justify-content-between align-items-end flex-wrap gap-2">
        <div>
          <div class="d-flex align-items-center gap-2 flex-wrap">
            <h2 class="row-title">開眼電影網 • 台灣院線即時榜</h2>
            <span class="badge bg-danger bg-opacity-75">{{ theater_source }}</span>
          </div>
          <p class="row-subtitle">點「立即購票」直達線上訂票，點海報看台灣真實觀影人次 • 共 {{ theater_movies|length }} 部</p>
        </div>
        {% if theater_movies %}
        <button
          type="button"
          id="toggleTheaterLayoutBtn"
          class="genre-pill py-1 px-3"
          onclick="toggleTheaterLayout()"
        >
          展開全部網格
        </button>
        {% endif %}
      </div>

      {% if theater_movies %}
      <div id="theaterMoviesContainer" class="carousel-row">
        {% for m in theater_movies %}
        <div class="poster-card">
          <a href="/movie/{{ m.id }}">
            <div class="poster-wrap">
              <img src="{{ m.poster }}" alt="{{ m.title }}" loading="lazy">
              <span class="rank-pill">TOP {{ loop.index }}</span>
              <span class="rating-pill">★ {{ m.rating }}</span>
            </div>
            <div class="movie-name">{{ m.title }}</div>
            {% if m.tfai_tickets_label %}
              <div class="movie-meta tw-ticket">🇹🇼 {{ m.tfai_tickets_label }}</div>
            {% else %}
              <div class="movie-meta">{{ m.year or m.release_date }} • 👥 {{ m.watchers_label }}</div>
            {% endif %}
          </a>
          <a
            href="/book/{{ m.id }}?chain=ezding&title={{ m.title }}"
            target="_blank"
            rel="noopener"
            data-title="{{ m.title }}"
            onclick="copyMovieTitle(this.dataset.title)"
            class="btn-card-book"
          >
            🎟️ 立即購票 ↗
          </a>
        </div>
        {% endfor %}
      </div>
      {% else %}
      <div class="detail-box text-secondary small">
        目前暫無院線片單資料，請確認 API 金鑰設定後重新整理。
      </div>
      {% endif %}

      {% if unmatched_titles %}
      <div class="px-3 mt-2">
        <div class="small text-secondary mb-1">其他院線上映新片（點擊直接訂票）：</div>
        <div class="d-flex flex-wrap gap-2">
          {% for title in unmatched_titles %}
          <a
            href="/book/0?chain=ezding&title={{ title }}"
            target="_blank"
            rel="noopener"
            data-title="{{ title }}"
            onclick="copyMovieTitle(this.dataset.title)"
            class="genre-pill"
          >
            🎟️ {{ title }} ↗
          </a>
          {% endfor %}
        </div>
      </div>
      {% endif %}
    </section>

    <!-- 本站熱門觀看排行 -->
    {% if top_viewed %}
    <section class="row-section">
      <div class="row-header d-flex justify-content-between align-items-center flex-wrap gap-2">
        <div>
          <h2 class="row-title">本站熱門觀看排行</h2>
          <p class="row-subtitle">
            {% if use_postgres %}
              🟢 雲端 PostgreSQL 永久資料庫即時統計（重啟不歸零）
            {% else %}
              🟡 本地 SQLite 資料庫統計（設定 DATABASE_URL 可升級永久保存）
            {% endif %}
          </p>
        </div>
      </div>
      <div class="carousel-row">
        {% for item in top_viewed %}
          {% if item.poster %}
          <a href="/movie/{{ item.id }}" class="poster-card">
            <div class="poster-wrap">
              <img src="{{ item.poster }}" alt="{{ item.title }}" loading="lazy">
              <span class="rating-pill">👁️ {{ item.views }} 人觀看</span>
            </div>
            <div class="movie-name">{{ item.title }}</div>
            <div class="movie-meta">本站熱門榜 #{{ loop.index }}</div>
          </a>
          {% else %}
          <a href="/movie/{{ item.id }}" class="provider-chip">
            👁️ {{ item.title }} <span class="text-warning">({{ item.views }} 人觀看)</span>
          </a>
          {% endif %}
        {% endfor %}
      </div>
    </section>
    {% endif %}

    <!-- 各大連鎖影城一鍵直達訂票入口 -->
    <div class="detail-box ticket-box">
      <h3 class="row-title mb-1">全台連鎖影城 • 一鍵直達線上訂票</h3>
      <p class="row-subtitle mb-3">點選影城系統即可直接進入選片與劃位頁面</p>
      <div class="d-flex flex-wrap gap-2">
        <a href="/book/0?chain=ezding" target="_blank" rel="noopener" class="btn-ticket">🎟️ ez訂 跨影城直接購票 ↗</a>
        <a href="/book/0?chain=vieshow" target="_blank" rel="noopener" class="btn btn-outline-warning btn-sm fw-bold">威秀影城直接購票 ↗</a>
        <a href="/book/0?chain=showtime" target="_blank" rel="noopener" class="btn btn-outline-warning btn-sm fw-bold">秀泰影城直接購票 ↗</a>
        <a href="/book/0?chain=ambassador" target="_blank" rel="noopener" class="btn btn-outline-warning btn-sm fw-bold">國賓影城直接購票 ↗</a>
        <a href="/book/0?chain=skcinemas" target="_blank" rel="noopener" class="btn btn-outline-warning btn-sm fw-bold">新光影城直接購票 ↗</a>
        <a href="/book/0?chain=miramar" target="_blank" rel="noopener" class="btn btn-outline-light btn-sm">美麗華影城購票 ↗</a>
      </div>
    </div>

    <!-- 最近搜尋紀錄 -->
    <div class="detail-box">
      <h3 class="row-title mb-2">最近搜尋紀錄</h3>
      {% if recent_searches %}
        <div class="d-flex flex-wrap gap-2">
          {% for kw in recent_searches %}
          <a href="/?q={{ kw }}" class="genre-pill">{{ kw }}</a>
          {% endfor %}
        </div>
      {% else %}
        <p class="text-secondary small mb-0">尚無搜尋紀錄（在上方搜尋欄輸入片名並送出後，系統會自動記錄於此）。</p>
      {% endif %}
    </div>

    <script>
      function toggleTheaterLayout() {
        const container = document.getElementById('theaterMoviesContainer');
        const btn = document.getElementById('toggleTheaterLayoutBtn');
        if (!container || !btn) return;
        if (container.classList.contains('carousel-row')) {
          container.classList.remove('carousel-row');
          container.classList.add('movie-grid');
          btn.textContent = '切換橫向滑動';
          btn.classList.add('active');
        } else {
          container.classList.remove('movie-grid');
          container.classList.add('carousel-row');
          btn.textContent = '展開全部網格';
          btn.classList.remove('active');
        }
      }
    </script>

  <!-- ==================== 4. 電影詳情、多維度精準人數、購票與影評頁 ==================== -->
  {% elif page == 'detail' and movie %}
    <section class="hero-banner mt-2" style="background-image: url('{{ movie.backdrop }}'); min-height: 290px;">
      <div class="hero-overlay">
        <a href="javascript:history.back()" class="badge bg-dark text-light border border-secondary mb-2 px-2 py-1">← 返回</a>
        {% if is_now_playing %}
          <span class="badge bg-warning text-dark fw-bold mb-2 ms-1 px-2 py-1">🎟️ 台灣院線現正熱映中</span>
        {% endif %}
        <h1 class="hero-title">{{ movie.title }}</h1>
        <div class="small text-light opacity-75 mb-2">
          上映日期：{{ movie.release_date }} ｜ 片長：{{ movie.runtime }} 分鐘 ｜ TMDB 評分：★ {{ movie.rating }}
        </div>
        <div class="d-flex flex-wrap gap-2 mb-3">
          {% if tfai_stats %}
            <span class="stat-badge border-warning text-warning">🇹🇼 全台真實購票 {{ tfai_stats.tickets_str }}</span>
          {% endif %}
          {% if ext_metrics.imdb_votes %}
            <span class="stat-badge">⭐ IMDb {{ ext_metrics.imdb_rating }}（{{ ext_metrics.imdb_votes }}）</span>
          {% endif %}
          {% if ext_metrics.yt_views %}
            <span class="stat-badge">▶️ 官方預告 {{ ext_metrics.yt_views }}</span>
          {% endif %}
          <span class="stat-badge">👁️ 本站累計 {{ local_views }} 人觀看</span>
        </div>
        <div class="d-flex flex-wrap gap-2">
          {% if is_now_playing %}
          <a
            href="/book/{{ movie.id }}?chain=ezding&title={{ movie.title }}"
            target="_blank"
            rel="noopener"
            data-title="{{ movie.title }}"
            onclick="copyMovieTitle(this.dataset.title)"
            class="btn-ticket"
          >
            🎟️ 立即線上購票 ↗
          </a>
          {% endif %}
          <a href="{{ gimy_url }}" target="_blank" rel="noopener" class="btn-netflix">
            ▶ 前往劇迷 Gimy 觀看
          </a>
        </div>
      </div>
    </section>

    <!-- 多來源精準觀影人次與熱度儀表板 -->
    <div class="detail-box">
      <div class="d-flex justify-content-between align-items-center flex-wrap gap-1 mb-2">
        <h2 class="row-title mb-0">多來源精準觀影人次與熱度統計</h2>
        <span class="badge {% if use_postgres %}bg-success{% else %}bg-secondary{% endif %} bg-opacity-75">
          {% if use_postgres %}雲端永久資料庫{% else %}本地 SQLite 模式{% endif %}
        </span>
      </div>
      <div class="metrics-grid">
        <div class="metric-card highlight-tw">
          <div class="finance-label">🇹🇼 台灣真實院線購票人次</div>
          {% if tfai_stats %}
            <div class="finance-val">{{ tfai_stats.tickets_str }}</div>
            <div class="finance-sub">資料來源：國家電影及視聽文化中心（TFAI）</div>
          {% else %}
            <div class="finance-val text-secondary" style="font-size: 0.82rem;">非近期台灣院線週報片單</div>
            <div class="finance-sub">來源：國家電影及視聽文化中心（TFAI）</div>
          {% endif %}
        </div>

        <div class="metric-card highlight-imdb">
          <div class="finance-label">⭐ IMDb 全球觀眾評分人數</div>
          {% if ext_metrics.imdb_votes %}
            <div class="finance-val text-warning">★ {{ ext_metrics.imdb_rating }} / {{ ext_metrics.imdb_votes }}</div>
            <div class="finance-sub">全球最大電影資料庫即時統計</div>
          {% else %}
            <div class="finance-val text-light" style="font-size: 0.82rem;">TMDB 全球 {{ movie.vote_count_str }} 人</div>
            <div class="finance-sub">
              {% if movie.imdb_id %}
                <a href="https://www.imdb.com/title/{{ movie.imdb_id }}/" target="_blank" rel="noopener" class="text-info">前往 IMDb 查看百萬級評分 ↗</a>
              {% else %}
                設定 OMDB_API_KEY 可自動顯示 IMDb 人數
              {% endif %}
            </div>
          {% endif %}
        </div>

        <div class="metric-card highlight-yt">
          <div class="finance-label">▶️ 官方預告片真實觀看次數</div>
          {% if ext_metrics.yt_views %}
            <div class="finance-val text-danger">{{ ext_metrics.yt_views }}</div>
            <div class="finance-sub">YouTube Data API v3 官方統計{% if ext_metrics.yt_likes %} • {{ ext_metrics.yt_likes }}{% endif %}</div>
          {% else %}
            <div class="finance-val text-light" style="font-size: 0.82rem;">{% if trailer_key %}已串接官方 HD 預告片{% else %}暫無官方預告片源{% endif %}</div>
            <div class="finance-sub">設定 YOUTUBE_API_KEY 可顯示精準觀看次數</div>
          {% endif %}
        </div>

        <div class="metric-card">
          <div class="finance-label">👁️ 本站累計觀看人數</div>
          <div class="finance-val text-info">{{ local_views }} 人次</div>
          <div class="finance-sub">
            {% if use_postgres %}PostgreSQL 雲端永久累計{% else %}SQLite 本機資料庫統計{% endif %}
          </div>
        </div>
      </div>
    </div>

    <!-- 一鍵直達購票專區 -->
    <div id="ticketing" class="detail-box {% if is_now_playing %}ticket-box{% endif %}">
      <div class="d-flex justify-content-between align-items-center flex-wrap gap-2 mb-1">
        <h2 class="row-title mb-0">
          {% if is_now_playing %}🎟️ 選擇地區與影城 • 點按鈕直接進入訂票{% else %}🎟️ 台灣院線上映狀態{% endif %}
        </h2>
        {% if is_now_playing %}
          <button
            type="button"
            data-title="{{ movie.title }}"
            onclick="copyMovieTitle(this.dataset.title)"
            class="btn btn-outline-warning btn-sm py-0 px-2"
            style="font-size: 0.76rem;"
          >
            📋 複製片名
          </button>
        {% endif %}
      </div>

      {% if is_now_playing %}
        <p class="row-subtitle mb-2">點選縣市後，直接點擊下方任一影城按鈕即可進入線上購票（同時自動複製片名）：</p>

        <div class="region-tabs mb-2" id="regionTabs">
          {% for reg in regional_ticketing %}
          <button
            type="button"
            class="region-btn {% if loop.first %}active{% endif %}"
            data-region="{{ reg.key }}"
            onclick="selectTicketRegion('{{ reg.key }}')"
          >
            {{ reg.name }}
          </button>
          {% endfor %}
        </div>

        <div class="bg-dark bg-opacity-75 border border-secondary border-opacity-50 rounded-3 p-3">
          <div class="d-flex justify-content-between align-items-center flex-wrap gap-1 mb-2">
            <span class="fw-bold text-warning" id="regTitle">台北市 主要上映影城</span>
            <span class="small text-light" id="regPrice">一般廳全票約 NT$330 – 400</span>
          </div>
          <div class="small text-light mb-2" id="regCinemas"></div>
          <div class="small text-secondary mb-3" id="regTip"></div>

          <div class="d-flex flex-wrap gap-2" id="regLinks"></div>
        </div>
      {% else %}
        <p class="small text-secondary mb-2">
          本片目前非台灣首輪院線熱映檔期（可能已下檔或改於串流平台上架），建議直接查看下方「合法串流觀看管道」。
        </p>
        <a href="/book/0?chain=atmovies" target="_blank" rel="noopener" class="btn btn-outline-warning btn-sm">
          查詢全台二輪與特映時刻表 ↗
        </a>
      {% endif %}
    </div>

    <!-- 台灣官方票房與全球製作規模卡片 -->
    <div class="detail-box">
      <div class="d-flex justify-content-between align-items-center mb-2">
        <h2 class="row-title mb-0">台灣與全球票房統計</h2>
        {% if movie.roi_label %}
          <span class="badge bg-success bg-opacity-75">全球票房回收 {{ movie.roi_label }}</span>
        {% endif %}
      </div>
      <div class="metrics-grid">
        {% if tfai_stats %}
        <div class="metric-card highlight-tw">
          <div class="finance-label">🇹🇼 台灣累計真實票房（TFAI）</div>
          <div class="finance-val">{{ tfai_stats.box_office_twd_str }}</div>
        </div>
        {% endif %}
        <div class="metric-card">
          <div class="finance-label">全球累計票房（Box Office）</div>
          <div class="finance-val">{{ movie.revenue_str }}</div>
        </div>
        <div class="metric-card">
          <div class="finance-label">電影製作預算（Budget）</div>
          <div class="finance-val text-light">{{ movie.budget_str }}</div>
        </div>
      </div>
    </div>

    <!-- 官方預告片播放器（YouTube 內嵌串流） -->
    <div class="detail-box">
      <div class="d-flex justify-content-between align-items-center flex-wrap gap-1 mb-2">
        <h2 class="row-title mb-0">官方預告片（YouTube 高畫質串流）</h2>
        <div class="d-flex align-items-center gap-1">
          {% if ext_metrics.yt_views %}
            <span class="badge bg-danger bg-opacity-75">▶️ {{ ext_metrics.yt_views }}</span>
          {% endif %}
          <span class="badge bg-secondary bg-opacity-50">HD</span>
        </div>
      </div>
      {% if trailer_key %}
        <div class="trailer-container">
          <iframe
            src="https://www.youtube.com/embed/{{ trailer_key }}?rel=0"
            title="{{ movie.title }} 官方預告片"
            referrerpolicy="strict-origin-when-cross-origin"
            allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
            allowfullscreen
          ></iframe>
        </div>
      {% else %}
        <div class="d-flex justify-content-between align-items-center flex-wrap gap-2 bg-dark border border-secondary border-opacity-50 rounded-3 p-3">
          <span class="small text-secondary">TMDB 資料庫暫無內嵌預告片源。</span>
          <a href="{{ yt_search_url }}" target="_blank" rel="noopener" class="btn btn-outline-light btn-sm">
            搜尋 YouTube 預告片 ↗
          </a>
        </div>
      {% endif %}
    </div>

    <!-- 口碑綜合進度條與簡介 -->
    <div class="detail-box">
      <div class="d-flex justify-content-between align-items-center mb-1">
        <span class="fw-bold small">影迷口碑綜合指數（基於 {{ movie.vote_count_str }} 位全球觀眾）</span>
        <span class="fw-bold text-warning">{{ score_percent }}%</span>
      </div>
      <div class="progress mb-3" style="height: 8px; background: #2a2a2a;">
        <div class="progress-bar bg-danger" role="progressbar" style="width: {{ score_percent }}%;"></div>
      </div>
      <p class="small text-light mb-0" style="line-height: 1.65;">{{ movie.overview }}</p>
    </div>

    <!-- 串流平台與劇迷 Gimy 觀看連結 -->
    <div class="detail-box">
      <h2 class="row-title mb-2">串流觀看管道</h2>
      {% if providers.flatrate or providers.rent or providers.buy %}
        {% if providers.flatrate %}
          <div class="small text-secondary mt-2 mb-1">台灣合法訂閱串流：</div>
          <div>
            {% for p in providers.flatrate %}
            <span class="provider-chip">
              {% if p.logo %}<img src="{{ p.logo }}" alt="{{ p.name }}">{% endif %}
              {{ p.name }}
            </span>
            {% endfor %}
          </div>
        {% endif %}

        {% if providers.rent %}
          <div class="small text-secondary mt-2 mb-1">線上單片租借：</div>
          <div>
            {% for p in providers.rent %}
            <span class="provider-chip">
              {% if p.logo %}<img src="{{ p.logo }}" alt="{{ p.name }}">{% endif %}
              {{ p.name }}
            </span>
            {% endfor %}
          </div>
        {% endif %}

        {% if providers.buy %}
          <div class="small text-secondary mt-2 mb-1">數位珍藏購買：</div>
          <div>
            {% for p in providers.buy %}
            <span class="provider-chip">
              {% if p.logo %}<img src="{{ p.logo }}" alt="{{ p.name }}">{% endif %}
              {{ p.name }}
            </span>
            {% endfor %}
          </div>
        {% endif %}
      {% else %}
        <div class="alert alert-secondary bg-dark text-light border-secondary small mb-0">
          台灣合法串流平台目前尚未上架（可能仍在院線熱映中）。
        </div>
      {% endif %}

      <div class="mt-3 pt-2 border-top border-secondary border-opacity-25">
        <a href="{{ gimy_url }}" target="_blank" rel="noopener" class="btn btn-outline-danger btn-sm fw-bold">
          🎬 搜尋「{{ movie.title }}」劇迷 Gimy 線上看 ↗
        </a>
      </div>
    </div>

    <!-- 雙欄口碑對比：台灣專業影評爬蟲 vs 全球觀眾影評 -->
    <div class="detail-box">
      <div class="row g-3">
        <div class="col-12 col-md-6">
          <h3 class="row-title mb-2">台灣影評媒體精選（即時爬蟲）</h3>
          {% if tw_reviews %}
            {% for r in tw_reviews %}
            <a href="{{ r.url }}" target="_blank" rel="noopener" class="d-block review-card">
              <div class="d-flex justify-content-between small text-danger fw-bold mb-1">
                <span>{{ r.source }}</span>
                <span>閱讀原文 ↗</span>
              </div>
              <div class="fw-bold small mb-1">{{ r.title }}</div>
              <div class="text-secondary" style="font-size: 0.78rem;">{{ r.snippet }}</div>
            </a>
            {% endfor %}
          {% else %}
            <p class="small text-secondary">電影神搜與雀雀看電影暫無此片專題文章。</p>
          {% endif %}
        </div>

        <div class="col-12 col-md-6">
          <h3 class="row-title mb-2">全球觀眾真實短評（TMDB）</h3>
          {% if global_reviews %}
            {% for r in global_reviews %}
            <div class="review-card global">
              <div class="d-flex justify-content-between small text-info fw-bold mb-1">
                <span>{{ r.author }}</span>
                <span>{{ r.rating }} • {{ r.date }}</span>
              </div>
              <div class="text-light" style="font-size: 0.8rem; line-height: 1.5;">{{ r.content }}</div>
            </div>
            {% endfor %}
          {% else %}
            <p class="small text-secondary">暫無全球觀眾文字評論。</p>
          {% endif %}
        </div>
      </div>
    </div>

    <!-- 同系列電影全集 -->
    {% if collection_movies %}
    <section class="row-section">
      <div class="row-header">
        <h2 class="row-title">{{ collection_name }} • 系列全集</h2>
        <p class="row-subtitle">依上映時間排序</p>
      </div>
      <div class="carousel-row">
        {% for m in collection_movies %}
        <a href="/movie/{{ m.id }}" class="poster-card">
          <div class="poster-wrap">
            <img src="{{ m.poster }}" alt="{{ m.title }}" loading="lazy">
            <span class="rating-pill">★ {{ m.rating }}</span>
          </div>
          <div class="movie-name">{{ m.title }}</div>
          <div class="movie-meta">{{ m.year or m.release_date }} • 👥 {{ m.watchers_label }}</div>
        </a>
        {% endfor %}
      </div>
    </section>
    {% endif %}

    <!-- 相似推薦海報牆 -->
    {% if recommendations %}
    <section class="row-section">
      <div class="row-header">
        <h2 class="row-title">喜歡這部片的人也看過</h2>
      </div>
      <div class="carousel-row">
        {% for m in recommendations %}
        <a href="/movie/{{ m.id }}" class="poster-card">
          <div class="poster-wrap">
            <img src="{{ m.poster }}" alt="{{ m.title }}" loading="lazy">
            <span class="rating-pill">★ {{ m.rating }}</span>
          </div>
          <div class="movie-name">{{ m.title }}</div>
          <div class="movie-meta">{{ m.year or m.release_date }} • 👥 {{ m.watchers_label }}</div>
        </a>
        {% endfor %}
      </div>
    </section>
    {% endif %}

    {% if is_now_playing %}
    <script>
      const REGION_DATA = {{ regional_ticketing_json | safe }};
      const MOVIE_ID = {{ movie.id }};
      const MOVIE_TITLE = {{ movie_title_json | safe }};

      function selectTicketRegion(regionKey) {
        const reg = REGION_DATA.find(item => item.key === regionKey) || REGION_DATA[0];
        if (!reg) return;

        document.querySelectorAll('#regionTabs .region-btn').forEach(btn => {
          btn.classList.toggle('active', btn.getAttribute('data-region') === reg.key);
        });

        document.getElementById('regTitle').textContent = reg.name + ' 主要上映影城';
        document.getElementById('regPrice').textContent = reg.price_range;
        document.getElementById('regCinemas').innerHTML =
          '<strong>代表影城據點：</strong>' + reg.cinemas.join('、');
        document.getElementById('regTip').innerHTML = '💡 ' + reg.tip;

        const encodedTitle = encodeURIComponent(MOVIE_TITLE);
        let linksHtml = '';
        reg.chains.forEach((chain, idx) => {
          const btnClass = idx === 0
            ? 'btn-ticket'
            : 'btn btn-outline-warning btn-sm fw-bold';
          const bookUrl = `/book/${MOVIE_ID}?chain=${chain.id}&title=${encodedTitle}`;
          linksHtml += `<a href="${bookUrl}" target="_blank" rel="noopener" onclick="copyMovieTitle(MOVIE_TITLE)" class="${btnClass}">🎟️ ${chain.name} ↗</a>`;
        });
        linksHtml += `<a href="${reg.atmovies_url}" target="_blank" rel="noopener" class="btn btn-outline-light btn-sm">開眼${reg.name}場次表 ↗</a>`;
        document.getElementById('regLinks').innerHTML = linksHtml;
      }

      document.addEventListener('DOMContentLoaded', () => {
        selectTicketRegion('taipei');
      });
    </script>
    {% endif %}
  {% endif %}

  <!-- 底部懸浮毛玻璃導覽列 -->
  <nav class="bottom-nav">
    <a href="/" class="nav-item-btn {% if page == 'home' %}active{% endif %}">
      <span class="icon">🏠</span>
      <span>首頁</span>
    </a>
    <a href="javascript:void(0)" onclick="document.getElementById('topSearchInput').focus();" class="nav-item-btn {% if page == 'search' %}active{% endif %}">
      <span class="icon">🔍</span>
      <span>搜尋</span>
    </a>
    <a href="/?tab=theaters" class="nav-item-btn {% if page == 'theaters' %}active{% endif %}">
      <span class="icon">🎟️</span>
      <span>開眼院線</span>
    </a>
  </nav>

  <script>
    function copyMovieTitle(title) {
      if (!title) return;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(title).catch(() => {});
      }
      const toast = document.getElementById('copyToast');
      if (toast) {
        toast.textContent = '已自動複製片名「' + title + '」，進入訂票頁可直接選片！';
        toast.style.display = 'block';
        clearTimeout(window._copyToastTimer);
        window._copyToastTimer = setTimeout(() => {
          toast.style.display = 'none';
        }, 3200);
      }
    }
  </script>

</body>
</html>
"""


# ==========================================
# 8. Flask 路由設定
# ==========================================
@app.route("/book/<int:movie_id>")
def direct_book(movie_id: int):
    chain = request.args.get("chain", "ezding").strip().lower()
    title = request.args.get("title", "").strip()

    if not title and movie_id > 0:
        data = tmdb_get(f"/movie/{movie_id}")
        title = (data.get("title") or data.get("original_title") or "").strip()

    if chain == "atmovies" and title:
        _, _, title_links = crawl_atmovies_now_playing()
        if title in title_links:
            return redirect(title_links[title])
        for k, link in title_links.items():
            if title in k or k in title:
                return redirect(link)

    target_url = BOOKING_CHAIN_URLS.get(chain, BOOKING_CHAIN_URLS["ezding"])
    return redirect(target_url)


@app.route("/")
def index():
    api_key_missing = not TMDB_API_KEY or "請在這裡" in TMDB_API_KEY
    genres = get_genres()
    query = request.args.get("q", "").strip()
    genre_id = request.args.get("genre", type=int)
    tab = request.args.get("tab", "")

    if tab == "theaters":
        theater_hero, theater_movies, theater_source, unmatched_titles = get_theater_showcase_data()
        recent_searches = get_recent_searches()
        top_viewed = get_top_viewed_movies()
        return render_template_string(
            HTML_TEMPLATE,
            page="theaters",
            genres=genres,
            selected_genre=None,
            query="",
            theater_hero=theater_hero,
            theater_movies=theater_movies,
            theater_source=theater_source,
            unmatched_titles=unmatched_titles,
            top_viewed=top_viewed,
            recent_searches=recent_searches,
            use_postgres=USE_POSTGRES,
            api_key_missing=api_key_missing,
        )

    if query:
        save_search_history(query)
        tfai_map = get_tfai_lookup_map()
        raw = tmdb_get(
            "/search/movie", {"query": query, "include_adult": "false"}
        ).get("results", [])
        grid_movies = format_movies(raw, only_released=False, tfai_map=tfai_map)
        return render_template_string(
            HTML_TEMPLATE,
            page="search",
            genres=genres,
            selected_genre=None,
            query=query,
            grid_movies=grid_movies,
            use_postgres=USE_POSTGRES,
            api_key_missing=api_key_missing,
        )

    if genre_id:
        today_str = date.today().isoformat()
        tfai_map = get_tfai_lookup_map()
        raw = tmdb_get(
            "/discover/movie",
            {
                "with_genres": genre_id,
                "release_date.lte": today_str,
                "sort_by": "popularity.desc",
            },
        ).get("results", [])
        grid_movies = format_movies(raw, only_released=True, tfai_map=tfai_map)
        genre_name = next((g["name"] for g in genres if g["id"] == genre_id), "分類")
        return render_template_string(
            HTML_TEMPLATE,
            page="genre",
            genres=genres,
            selected_genre=genre_id,
            selected_genre_name=genre_name,
            query="",
            grid_movies=grid_movies,
            use_postgres=USE_POSTGRES,
            api_key_missing=api_key_missing,
        )

    hero, sections = get_home_data()
    return render_template_string(
        HTML_TEMPLATE,
        page="home",
        genres=genres,
        selected_genre=None,
        query="",
        hero=hero,
        sections=sections,
        use_postgres=USE_POSTGRES,
        api_key_missing=api_key_missing,
    )


@app.route("/movie/<int:movie_id>")
def movie_detail(movie_id: int):
    api_key_missing = not TMDB_API_KEY or "請在這裡" in TMDB_API_KEY
    data = tmdb_get(f"/movie/{movie_id}", {"append_to_response": "recommendations,external_ids"})
    if not data or not data.get("id"):
        return "找不到該電影資料", 404

    title = data.get("title") or data.get("original_title", "未命名電影")
    rating = round(float(data.get("vote_average", 0)), 1)
    vote_count = int(data.get("vote_count") or 0)
    revenue = int(data.get("revenue") or 0)
    budget = int(data.get("budget") or 0)
    rel_date = data.get("release_date") or ""
    poster_path = data.get("poster_path") or ""
    imdb_id = (data.get("imdb_id") or data.get("external_ids", {}).get("imdb_id") or "").strip()

    local_views = record_movie_view(movie_id, title, poster_path)

    now_playing_raw = tmdb_get("/movie/now_playing", {"region": "TW", "page": 1}).get("results", [])
    now_playing_ids = {m.get("id") for m in now_playing_raw if m.get("id")}
    is_recent_release = False
    if rel_date:
        try:
            days_since = (date.today() - date.fromisoformat(rel_date)).days
            if 0 <= days_since <= 75:
                is_recent_release = True
        except ValueError:
            pass
    is_now_playing = (movie_id in now_playing_ids) or is_recent_release

    roi_label = ""
    if budget > 0 and revenue > 0:
        roi_label = f"{revenue / budget:.1f} 倍"

    movie = {
        "id": data["id"],
        "imdb_id": imdb_id,
        "title": title,
        "overview": data.get("overview") or "暫無中文劇情簡介。",
        "backdrop": (
            f"{BACKDROP_BASE}{data['backdrop_path']}"
            if data.get("backdrop_path")
            else (f"{IMG_BASE}{poster_path}" if poster_path else "")
        ),
        "rating": rating,
        "vote_count": vote_count,
        "vote_count_str": f"{vote_count:,}",
        "revenue_str": format_box_office_usd(revenue),
        "budget_str": format_box_office_usd(budget),
        "roi_label": roi_label,
        "release_date": rel_date or "未知",
        "runtime": data.get("runtime") or "未知",
    }

    trailer_key = get_trailer_key(movie_id)
    yt_search_url = f"https://www.youtube.com/results?search_query={quote(title + ' 預告片')}"
    tfai_stats = get_tfai_movie_stats(title)
    ext_metrics = get_external_audience_metrics(movie_id, imdb_id, trailer_key)

    providers = get_taiwan_providers(movie_id)
    tw_reviews = get_taiwan_media_reviews(title)
    global_reviews = get_global_reviews(movie_id)

    if GIMY_DOMAIN:
        gimy_url = f"{GIMY_DOMAIN}/search/-------------.html?wd={quote(title)}"
    else:
        gimy_url = f"https://www.google.com/search?q={quote(title + ' 劇迷 Gimy 線上看')}"

    collection_name = None
    collection_movies = []
    belongs = data.get("belongs_to_collection")
    if belongs and belongs.get("id"):
        col_data = tmdb_get(f"/collection/{belongs['id']}")
        collection_name = col_data.get("name", "同系列作品")
        parts = sorted(
            col_data.get("parts", []),
            key=lambda x: x.get("release_date") or "9999-99-99",
        )
        collection_movies = format_movies(parts, only_released=False)

    rec_raw = data.get("recommendations", {}).get("results", [])
    recommendations = format_movies(rec_raw, only_released=True)[:12]
    score_percent = min(100, max(10, int(rating * 10)))

    return render_template_string(
        HTML_TEMPLATE,
        page="detail",
        genres=[],
        selected_genre=None,
        query="",
        movie=movie,
        is_now_playing=is_now_playing,
        regional_ticketing=TAIWAN_REGIONAL_TICKETING,
        regional_ticketing_json=json.dumps(TAIWAN_REGIONAL_TICKETING, ensure_ascii=False).replace("</", "<\\/"),
        movie_title_json=json.dumps(title, ensure_ascii=False).replace("</", "<\\/"),
        local_views=local_views,
        tfai_stats=tfai_stats,
        ext_metrics=ext_metrics,
        trailer_key=trailer_key,
        yt_search_url=yt_search_url,
        providers=providers,
        tw_reviews=tw_reviews,
        global_reviews=global_reviews,
        gimy_url=gimy_url,
        collection_name=collection_name,
        collection_movies=collection_movies,
        recommendations=recommendations,
        score_percent=score_percent,
        use_postgres=USE_POSTGRES,
        api_key_missing=api_key_missing,
    )


init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
