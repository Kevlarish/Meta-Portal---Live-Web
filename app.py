"""META.PORTAL versi web (Flask), diperkeras. Lokal: python app.py -> http://127.0.0.1:5000

Variabel lingkungan (semua opsional):
  DATA_DIR       folder users.json / messages.json / secret.key (sebaiknya di luar folder aplikasi)
  SECRET_KEY     kunci sesi; kalau kosong dibuat otomatis di DATA_DIR/secret.key (izin 600)
  PROD=1         aktifkan cookie Secure dan HSTS (wajib di server HTTPS)
  TRUSTED_PROXY=1  percayai header X-Forwarded-For (PythonAnywhere berada di belakang proxy)
  FLASK_DEBUG=1  mode debug (hanya untuk lokal)
"""
from __future__ import annotations

import hashlib
import hmac
import math
import os
import re
import secrets
import threading
import time
import unicodedata
from collections import defaultdict, deque
from datetime import timedelta
from difflib import SequenceMatcher
from functools import wraps
from pathlib import Path

from flask import Flask, flash, jsonify, redirect, render_template, request, session, url_for

from web_models import (
    DEFAULT_ADMIN_USERNAME, EMAIL_RE, MAX_PASSWORD_LEN, MIN_PASSWORD_LEN, TOURNAMENT_STATUSES, USERNAME_RE,
    ForumStore, LiveChatStore, MessageStore, NewsStore, PickemStore, StoreError, TournamentStore, UserStore
)
from portal_data import (
    DETAILED_MATCH_T1_PRX, LIVE_WATCH_MATCH, MASTER_SANTIAGO_DATA,
    NEWS_ARTICLES, PLAYER_F0RSAKEN, RESULT_MATCHES_LIST,
    STATS_PLAYERS_DATA, TEAM_PAPER_REX, UPCOMING_MATCHES_LIST,
    get_watch_match
)

BASE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", BASE))
DATA_DIR.mkdir(parents=True, exist_ok=True)
PROD = os.environ.get("PROD") == "1"


def _load_secret_key() -> str:
    if os.environ.get("SECRET_KEY"):
        return os.environ["SECRET_KEY"]
    key_file = DATA_DIR / "secret.key"
    if not key_file.exists():
        try:
            fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(secrets.token_hex(32))
        except FileExistsError:
            pass
    try:
        os.chmod(key_file, 0o600)
    except OSError:
        pass
    return key_file.read_text().strip()


app = Flask(__name__)
app.secret_key = _load_secret_key()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=PROD,
    MAX_CONTENT_LENGTH=64 * 1024,
)
if os.environ.get("TRUSTED_PROXY") == "1":
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)

# ------------------------------------------------------------------ sesi
SERVER_BOOT_ID = secrets.token_hex(8)
IDLE_TIMEOUT_SECONDS = 15 * 60
ABSOLUTE_TIMEOUT_SECONDS = 2 * 3600
app.permanent_session_lifetime = timedelta(seconds=ABSOLUTE_TIMEOUT_SECONDS)

USERS_FILE = DATA_DIR / "users.json"
MESSAGES_FILE = DATA_DIR / "messages.json"
FORUM_FILE = DATA_DIR / "forum.json"
PICKEM_FILE = DATA_DIR / "pickems.json"
CHAT_FILE = DATA_DIR / "live_chat.json"
TOURNAMENTS_FILE = DATA_DIR / "tournaments.json"
NEWS_FILE = DATA_DIR / "news.json"

NEWS = ['DRX Calls up academy teams player "yong" to main rosters', "M80 Statement",
        "Nongshim Red Force make a legendary history", "Paper Rex dominates NRG",
        'FunPlusPhoenix sign "Sacy" to the squad', "Tenz retirement"]
NEWS_SLUG_MAP = {
    'DRX Calls up academy teams player "yong" to main rosters': "drx-calls-up-yong",
    "M80 Statement": "m80-statement",
    "Nongshim Red Force make a legendary history": "nongshim-red-force-history",
    "Paper Rex dominates NRG": "paper-rex-dominates-nrg",
    'FunPlusPhoenix sign "Sacy" to the squad': "funplusphoenix-sign-sacy",
    "Tenz retirement": "tenz-retirement"
}
MATCHES = [("BLG", "TL", "Sat, 25 Nov"), ("RRQ", "T1", "Sat, 25 Nov"), ("C9", "PRX", "Sun, 26 Nov"),
           ("VIT", "NRG", "Sun, 26 Nov"), ("WOL", "EDG", "Mon, 27 Nov"), ("FPX", "AG", "Mon, 27 Nov"),
           ("VKS", "GEN", "Tue, 28 Nov")]
LIVE = [("Masters Santiago", "19 Nov - 5 Dec", "#8a2be2"), ("VCL Korea", "19 Dec - 27 Dec", "#17b890")]
UPCOMING = [("VCL China", "20 Jan - 05 Feb", "#17b890"), ("CN Stage 1", "1 Feb", "#e0263b"),
            ("EMEA Stage 1", "1 Feb", "#b6e01b"), ("APAC Stage 1", "8 Feb", "#19b8e6"),
            ("AMER Stage 1", "11 Feb", "#f07a1d")]
TEAM_COLORS = {"BLG": "#2f6fe0", "TL": "#17358a", "RRQ": "#e8801f", "T1": "#d4202f", "C9": "#2aa6e0",
               "PRX": "#c01b2e", "VIT": "#f2c200", "NRG": "#e4402a", "WOL": "#f0a000", "EDG": "#6b7078",
               "FPX": "#c0222b", "AG": "#d8203c", "VKS": "#3a3f46", "GEN": "#c79a2b"}
TEAMS = {"None", *TEAM_COLORS}

LOGOS_DIR = BASE / "static" / "assets" / "logos"
TEAM_LOGOS: dict[str, str] = {
    # Home / Core VCT teams
    "AG": "600px-All_Gamers_full_allmode.png",
    "BBL": "600px-BBL_Esports_2022_full_darkmode.png",
    "BLG": "blg.png",
    "C9": "Cloud9_2023_full_allmode.png",
    "DFM": "600px-DetonatioN_FocusMe_2022_full_darkmode.png",
    "DRG": "600px-Dragon_Ranger_Gaming_full_allmode.png",
    "DRX": "600px-DRX_2026_full_darkmode.png",
    "EDG": "600px-EDward_Gaming_2017_darkmode.png",
    "EG": "600px-Evil_Geniuses_2024_full_darkmode.png",
    "EGA": "600px-Evil_Geniuses_2024_full_darkmode.png",
    "FNC": "600px-Fnatic_2020_full_darkmode.png",
    "FPX": "600px-FunPlus_Phoenix_2021_allmode.png",
    "FS": "600px-FULL_SENSE_2025_full_darkmode.png",
    "GEN": "600px-Gen.G_Esports_2026_allmode.png",
    "KRU": "600px-KRÜ_Blaze_2024_allmode.png",
    "KRÜ": "600px-KRÜ_Blaze_2024_allmode.png",
    "LEV": "600px-Leviatan_2023_full_allmode.png",
    "M80": "600px-M80_2023_allmode.png",
    "MIBR": "600px-MIBR_2018_darkmode.png",
    "NRG": "NRG_2024_allmode.png",
    "PRX": "prx.png",
    "RRQ": "600px-Rex_Regum_Qeon_full_darkmode.png",
    "SEN": "600px-Sentinels_2025_full_darkmode.png",
    "T1": "T1_2019_full_allmode.png",
    "TE": "600px-Trace_Esports_2025_allmode.png",
    "TEC": "Titan_Esports_Club_2025_full_darkmode.png",
    "TL": "600px-Team_Liquid_2024_full_darkmode.png",
    "TLB": "600px-Team_Liquid_2024_full_darkmode.png",
    "TYL": "600px-TyLoo_2016_allmode.png",
    "VIT": "600px-Team_Vitality_2026_full_darkmode.png",
    "VKS": "600px-Keyd_Stars_2022_allmode (1).png",
    "WOL": "600px-Wolves_Esports_full_darkmode.png",
    "XLG": "600px-XLG_China_2024_allmode.png",
    # Upcoming & Result matches (Challengers / Game Changers)
    "AKA": "aka hero.png",
    "AZR": "Azure GC.png",
    "BAR": "600px-FC_Barcelona_2002_allmode.png",
    "CGN": "600px-CGN_Esports_full_darkmode.png",
    "DIV1": "Division One.png",
    "DNS": "600px-DNSTY_full_darkmode.png",
    "F9": "600px-F9_EICAR_darkmode.png",
    "FF": "600px-Fire_Flux_Esports_full_darkmode.png",
    "FKS": "600px-FOKUS_full_allmode.png",
    "FLC": "600px-Team_Falcons_2022_full_darkmode.png",
    "HGE": "600px-HGE_Esports_2024_full_darkmode.png",
    "INS": "600px-Insomnia_Japanese_Team_May_2026_full_allmode.webp.png",
    "IVY": "IVY_allmode.png",
    "LPQ": "Lost Puppies Quackers.png",
    "NBG": "600px-Nightblood_Gaming_darkmode.png",
    "NOV": "600px-NOVO_Esports_2024_full_allmode.png",
    "NUX": "nuxeria.png",
    "OLM": "Olimpo Gold.png",
    "OTK": "600px-Otakar_Esports_darkmode.png",
    "PAY": "paysunda.png",
    "PGN": "Pigeons.png",
    "QOR": "600px-QoR_2022_allmode.png",
    "RBN": "REBORN_full_darkmode.png",
    "RBT": "600px-Ramboot_Club_2022_full_darkmode.png",
    "RDL": "Riddle_2021_darkmode_full.png",
    "REM": "remo esports.png",
    "RGN": "600px-REIGNITE_2022_full_darkmode.png",
    "ROSE": "ROSE.png",
    "RZN": "600px-RIZON_2023_full_darkmode.png",
    "SRB": "600px-Shopify_Rebellion_Black_darkmode.png",
    "SRG": "600px-Shopify_Rebellion_Gold_darkmode.png",
    "TRN": "6918ee7881d6e.png",
    "UND": "underhounds.png",
    "WEC": "WeChamp_logo.png",
}

TEAM_NAME_TO_CODE: dict[str, str] = {
    "BILIBILI GAMING": "BLG",
    "TEAM LIQUID": "TL",
    "TEAM LIQUID BRAZIL": "TLB",
    "CLOUD 9": "C9",
    "CLOUD9": "C9",
    "PAPER REX": "PRX",
    "REX REGUM QEON": "RRQ",
    "TEAM VITALITY": "VIT",
    "FNATIC": "FNC",
    "SENTINELS": "SEN",
    "LEVIATÁN": "LEV",
    "LEVIATAN": "LEV",
    "TRACE ESPORTS": "TE",
    "XLG ESPORTS": "XLG",
    "BBL ESPORTS": "BBL",
    "KRÜ BLAZE": "KRÜ",
    "KRU BLAZE": "KRU",
    "SHOPIFY REBELLION BLACK": "SRB",
    "SHOPIFY REBELLION GOLD": "SRG",
}


def team_logo_url(code: str | None) -> str | None:
    """Kembalikan URL statis logo tim untuk kode/nama tim, atau None bila tidak tersedia."""
    if not code:
        return None
    key = str(code).strip().upper()
    if not key or key in ("NONE", "TBD"):
        return None
    resolved = key if key in TEAM_LOGOS else TEAM_NAME_TO_CODE.get(key, "")
    filename = TEAM_LOGOS.get(resolved)
    if not filename or not (LOGOS_DIR / filename).is_file():
        return None
    return url_for("static", filename=f"assets/logos/{filename}")


# ------------------------------------------------------------------ pembatas percobaan
class RateLimiter:
    """Batas percobaan gagal dalam jendela waktu (dalam memori, per proses)."""

    def __init__(self, limit: int, window: int):
        self.limit, self.window = limit, window
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque:
        q = self._hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        if not q:
            self._hits.pop(key, None)
            return deque()
        return q

    def wait(self, key: str) -> int:
        now = time.time()
        with self._lock:
            q = self._prune(key, now)
            return int(self.window - (now - q[0])) + 1 if len(q) >= self.limit else 0

    def hit(self, key: str) -> None:
        now = time.time()
        with self._lock:
            if len(self._hits) > 20000:
                for k in list(self._hits):
                    self._prune(k, now)
            self._hits[key].append(now)

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


LOGIN_USER = RateLimiter(5, 15 * 60)
LOGIN_IP = RateLimiter(20, 15 * 60)
REGISTER_IP = RateLimiter(10, 60 * 60)
PASSWORD_FAIL = RateLimiter(5, 15 * 60)


def client_ip() -> str:
    return request.remote_addr or "?"


def minutes(seconds: int) -> int:
    return max(1, math.ceil(seconds / 60))


# ------------------------------------------------------------------ util
def get_store() -> UserStore:
    return UserStore(USERS_FILE)


def get_msgs() -> MessageStore:
    return MessageStore(MESSAGES_FILE)


def get_forum() -> ForumStore:
    return ForumStore(FORUM_FILE)


def get_pickem() -> PickemStore:
    return PickemStore(PICKEM_FILE)


def get_chat() -> LiveChatStore:
    return LiveChatStore(CHAT_FILE)


def _default_tournaments_seed() -> list[dict]:
    seed: list[dict] = []
    seen: set[str] = set()
    for name, dates, color in LIVE:
        seed.append({"name": name, "organizer": "Riot Games", "status": "LIVE", "dates": dates, "color": color})
        seen.add(name.lower())
    for name, dates, color in UPCOMING:
        if name.lower() in seen:
            continue
        seed.append({"name": name, "organizer": "Riot Games", "status": "Upcoming", "dates": dates, "color": color})
        seen.add(name.lower())
    if MASTER_SANTIAGO_DATA["name"].lower() not in seen:
        seed.append({
            "name": MASTER_SANTIAGO_DATA["name"],
            "organizer": "Riot Games",
            "status": "Active",
            "dates": MASTER_SANTIAGO_DATA["dates"],
            "color": "#8a2be2",
        })
    return seed


def get_tournaments() -> TournamentStore:
    return TournamentStore(TOURNAMENTS_FILE)


def get_news() -> NewsStore:
    return NewsStore(NEWS_FILE)


def _require_admin_api():
    if not session.get("user"):
        return jsonify({"ok": False, "message": "Silakan login sebagai admin terlebih dahulu."}), 401
    if not _is_admin_session():
        return jsonify({"ok": False, "message": "Akses ditolak. Khusus akun admin."}), 403
    return None


# Seed akun admin default (PBKDF2-HMAC-SHA256) saat startup untuk demo/dev IMPAL
try:
    get_store().ensure_default_admin()
except StoreError as _admin_seed_err:
    app.logger.warning("Tidak dapat memastikan akun admin default: %s", _admin_seed_err)


def _is_admin_session() -> bool:
    current_user = session.get("user")
    if not current_user or session.get("role") != "admin":
        return False
    rec = get_store().users.get(current_user.lower())
    return bool(rec and rec.get("role") == "admin")


def _safe_admin_next(raw_next: str | None) -> str:
    candidate = (raw_next or "").strip()
    if candidate.startswith("/admin") or candidate.startswith("/developer"):
        if not candidate.startswith("//") and "\\" not in candidate:
            return candidate
    return url_for("admin_panel")


def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get("user"):
            flash("Silakan login terlebih dahulu untuk mengakses halaman ini.", "warn")
            return redirect(url_for("login", next=request.full_path.rstrip("?")))
        return f(*args, **kwargs)
    return decorated_function


def admin_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        target = request.full_path.rstrip("?")
        if not session.get("user"):
            flash("Silakan login menggunakan akun admin untuk mengakses Meta Portal Panel.", "warn")
            return redirect(url_for("admin_login", next=target))
        if not _is_admin_session():
            flash("Akses ditolak. Halaman Developer Mode / Meta Portal Panel khusus akun admin.", "error")
            return redirect(url_for("admin_login", next=target))
        return f(*args, **kwargs)
    return decorated_function


def get_user_fingerprint(user_data: dict) -> str:
    raw = f"{user_data.get('username', '')}:{user_data.get('hash', '')}:{user_data.get('salt', '')}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def refresh_session_sig() -> None:
    rec = get_store().users.get(session.get("user", "").lower())
    if rec:
        session["user_sig"] = get_user_fingerprint(rec)


def csrf_token() -> str:
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    return session["csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token


def force_terminate_session(reason: str, message: str, category: str = "error"):
    was_admin = session.get("role") == "admin"
    session.clear()
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "valid": False, "reason": reason, "message": message}), 401
    flash(message, category)
    return redirect(url_for("admin_login" if was_admin else "login"))


# ------------------------------------------------------------------ hook request
@app.before_request
def check_active_account_and_timeout():
    if request.endpoint == "static":
        return
    current_user = session.get("user")
    if not current_user:
        return
    now = time.time()
    last_active, login_at = session.get("last_active"), session.get("login_at")

    if session.get("boot_id") != SERVER_BOOT_ID or last_active is None or login_at is None:
        return force_terminate_session("invalid_session", "Sesi diperbarui oleh sistem. Silakan login kembali.", "warn")

    record = get_store().users.get(current_user.lower())
    if not record:
        return force_terminate_session("deleted", "Akun Anda sudah tidak aktif atau telah dihapus.", "error")
    if session.get("user_sig") != get_user_fingerprint(record):
        return force_terminate_session("credentials_changed", "Kredensial akun telah berubah. Silakan login ulang.", "warn")
    if now - last_active > IDLE_TIMEOUT_SECONDS:
        return force_terminate_session("timeout", "Sesi Anda berakhir karena tidak ada aktivitas (Idle Timeout).", "warn")
    if now - login_at > ABSOLUTE_TIMEOUT_SECONDS:
        return force_terminate_session("absolute_timeout", "Batas waktu sesi maksimal telah tercapai. Silakan login kembali.", "warn")

    if request.path != "/api/session-check":
        session["last_active"] = now
        session.modified = True


@app.before_request
def csrf_protect():
    if request.method in ("GET", "HEAD", "OPTIONS") or request.endpoint == "static":
        return
    sent = (request.form.get("csrf_token") or request.headers.get("X-CSRF-Token") or "").encode()
    good = (session.get("csrf") or "").encode()
    if good and hmac.compare_digest(sent, good):
        return
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "message": "Token keamanan tidak valid. Muat ulang halaman."}), 403
    if request.endpoint == "logout":
        session.clear()
        return redirect(url_for("login"))
    if request.endpoint == "admin_logout":
        session.clear()
        return redirect(url_for("admin_login"))
    flash("Formulir kedaluwarsa. Silakan coba lagi.", "warn")
    if request.endpoint == "admin_login":
        return redirect(url_for("admin_login"))
    return redirect(url_for("register" if request.endpoint == "register" else "login"))


@app.after_request
def security_headers(resp):
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    resp.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; img-src 'self' data: https: http:; frame-src 'self' https://www.youtube.com; "
        "connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
    if PROD:
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    if request.endpoint != "static":
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        resp.headers["Pragma"] = "no-cache"
        resp.headers["Expires"] = "0"
    return resp


@app.context_processor
def inject():
    return {
        "user": session.get("user"),
        "is_admin": _is_admin_session(),
        "colors": TEAM_COLORS,
        "team_logo_url": team_logo_url,
    }


@app.errorhandler(StoreError)
def store_error(e):
    app.logger.error("StoreError: %s", e)
    if request.path.startswith("/api/"):
        return jsonify({"ok": False, "message": "Data sedang tidak dapat diakses. Coba lagi nanti."}), 503
    return "Layanan data sedang tidak tersedia. Coba lagi nanti.", 503


@app.errorhandler(413)
def too_large(e):
    return jsonify({"ok": False, "message": "Permintaan terlalu besar."}), 413


# ------------------------------------------------------------------ halaman
@app.route("/api/session-check")
def session_check():
    if not session.get("user"):
        return jsonify({"valid": False, "reason": "unauthenticated"}), 401
    return jsonify({"valid": True, "user": session["user"]})


@app.route("/")
def index():
    return redirect(url_for("home" if session.get("user") else "login"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("user"):
        return redirect(url_for("home"))
    if request.method == "POST":
        u, p = request.form.get("username", "").strip()[:64], request.form.get("password", "")
        ip = client_ip()
        key = f"{ip}|{u.lower()}"
        wait = max(LOGIN_IP.wait(ip), LOGIN_USER.wait(key))
        if wait:
            flash(f"Terlalu banyak percobaan gagal. Coba lagi dalam {minutes(wait)} menit.", "error")
            return render_template("login.html"), 429
        if not u or not p:
            flash("Username dan password wajib diisi.", "warn")
        else:
            store = get_store()
            if store.authenticate(u, p):
                record = get_store().users.get(u.lower())
                if record is None:
                    flash("Username atau password salah.", "error")
                    return render_template("login.html")
                now = time.time()
                LOGIN_USER.reset(key)
                session.clear()
                session.permanent = True
                session["user"] = record["username"]
                session["role"] = record.get("role", "user")
                session["boot_id"] = SERVER_BOOT_ID
                session["user_sig"] = get_user_fingerprint(record)
                session["login_at"] = now
                session["last_active"] = now
                return redirect(url_for("home"))
            LOGIN_IP.hit(ip)
            LOGIN_USER.hit(key)
            flash("Username atau password salah.", "error")
    return render_template("login.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if session.get("user"):
        return redirect(url_for("home"))
    if request.method == "POST":
        ip = client_ip()
        wait = REGISTER_IP.wait(ip)
        if wait:
            flash(f"Terlalu banyak percobaan pendaftaran. Coba lagi dalam {minutes(wait)} menit.", "error")
            return render_template("register.html"), 429
        REGISTER_IP.hit(ip)
        f = request.form
        u, e = f.get("username", "").strip(), f.get("email", "").strip()
        p, c = f.get("password", ""), f.get("confirm", "")
        if not all((u, e, p, c)):
            flash("Semua kolom wajib diisi.", "warn")
        elif not USERNAME_RE.fullmatch(u):
            flash("Username 3-20 karakter: hanya huruf, angka, dan underscore.", "warn")
        elif not EMAIL_RE.fullmatch(e) or len(e) > 254:
            flash("Format email tidak valid.", "warn")
        elif not MIN_PASSWORD_LEN <= len(p) <= MAX_PASSWORD_LEN:
            flash(f"Password harus {MIN_PASSWORD_LEN}-{MAX_PASSWORD_LEN} karakter.", "warn")
        elif p != c:
            flash("Konfirmasi password tidak sama.", "warn")
        else:
            ok, msg = get_store().register(u, e, p)
            if ok:
                flash(msg + " Silakan login.", "ok")
                return redirect(url_for("login"))
            flash(msg, "error")
    return render_template("register.html")


@app.route("/home")
@login_required
def home():
    all_tournaments = get_tournaments().get_all(_default_tournaments_seed())
    live_events = [
        (t["name"], t.get("dates") or t.get("organizer", ""), t.get("color") or "#8a2be2")
        for t in all_tournaments
        if t.get("status") == "LIVE"
    ]
    upcoming_events = [
        (t["name"], t.get("dates") or t.get("organizer", ""), t.get("color") or "#17b890")
        for t in all_tournaments
        if t.get("status") == "Upcoming"
    ]

    all_news = get_news().get_all(NEWS_ARTICLES)
    hero_article = next((n for n in all_news if n.get("slug") == "carlotta-sign-with-fnatic"), None)
    if hero_article is None and all_news:
        hero_article = next((n for n in all_news if n.get("featured")), all_news[0])
    hero_slug = hero_article.get("slug") if hero_article else "carlotta-sign-with-fnatic"
    news_list = [n["title"] for n in all_news if n.get("slug") != hero_slug]
    news_slug_map = {n["title"]: n["slug"] for n in all_news}

    return render_template(
        "home.html",
        news=news_list,
        news_slugs=news_slug_map,
        hero_article=hero_article,
        matches=MATCHES,
        live=live_events,
        upcoming=upcoming_events
    )


@app.route("/logout", methods=["GET", "POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


# ============================================================
# DEVELOPER MODE / META PORTAL PANEL (ADMIN AUTH REQUIRED)
# ============================================================
@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    next_url = _safe_admin_next(request.values.get("next"))
    if _is_admin_session():
        return redirect(next_url)

    error_msg = None
    entered_username = ""
    if request.method == "POST":
        u = request.form.get("username", "").strip()[:64]
        p = request.form.get("password", "")
        entered_username = u
        ip = client_ip()
        key = f"admin|{ip}|{u.lower()}"
        wait = max(LOGIN_IP.wait(ip), LOGIN_USER.wait(key))
        if wait:
            error_msg = f"Terlalu banyak percobaan gagal. Coba lagi dalam {minutes(wait)} menit."
            flash(error_msg, "error")
            return render_template("admin_login.html", error=error_msg, entered_username=entered_username, next_url=next_url), 429
        if not u or not p:
            error_msg = "Username dan password admin wajib diisi."
            flash(error_msg, "warn")
        else:
            store = get_store()
            store.ensure_default_admin()
            if store.authenticate(u, p):
                record = get_store().users.get(u.lower())
                if record is None or record.get("role") != "admin":
                    LOGIN_USER.hit(key)
                    error_msg = "Akun ini tidak memiliki akses admin untuk Developer Mode / Meta Portal Panel."
                    flash(error_msg, "error")
                    return render_template("admin_login.html", error=error_msg, entered_username=entered_username, next_url=next_url), 403
                now = time.time()
                LOGIN_USER.reset(key)
                session.clear()
                session.permanent = True
                session["user"] = record["username"]
                session["role"] = "admin"
                session["boot_id"] = SERVER_BOOT_ID
                session["user_sig"] = get_user_fingerprint(record)
                session["login_at"] = now
                session["last_active"] = now
                return redirect(next_url)
            LOGIN_IP.hit(ip)
            LOGIN_USER.hit(key)
            error_msg = "Username atau password admin salah."
            flash(error_msg, "error")
            return render_template("admin_login.html", error=error_msg, entered_username=entered_username, next_url=next_url), 401

    return render_template("admin_login.html", error=error_msg, entered_username=entered_username, next_url=next_url)


@app.route("/admin/logout", methods=["POST"])
def admin_logout():
    session.clear()
    flash("Anda telah keluar dari Meta Portal Panel.", "ok")
    return redirect(url_for("admin_login"))


@app.route("/admin")
@app.route("/developer")
@admin_required
def admin_panel():
    active_section = request.args.get("section", "overview").lower()
    if active_section not in ("overview", "news"):
        active_section = "overview"

    tournaments = get_tournaments().get_all(_default_tournaments_seed())
    news_list = get_news().get_all(NEWS_ARTICLES)
    news_categories = [
        "Breaking News",
        "Community",
        "Roster Move",
        "Official",
        "Tournament",
        "Match Recap",
        "Update",
        "News",
    ]

    return render_template(
        "admin_panel.html",
        active_section=active_section,
        admin_username=session.get("user") or DEFAULT_ADMIN_USERNAME,
        tournaments=tournaments,
        tournament_statuses=TOURNAMENT_STATUSES,
        news_list=news_list,
        news_categories=news_categories,
    )


@app.route("/api/admin/tournaments", methods=["GET"])
def api_admin_tournaments_list():
    err = _require_admin_api()
    if err:
        return err
    return jsonify({"ok": True, "items": get_tournaments().get_all(_default_tournaments_seed())})


@app.route("/api/admin/tournaments", methods=["POST"])
def api_admin_tournaments_create():
    err = _require_admin_api()
    if err:
        return err
    store = get_tournaments()
    store.ensure_seeded(_default_tournaments_seed())
    ok, msg, record = store.create(body())
    return jsonify({"ok": ok, "message": msg, "item": record}), (201 if ok else 400)


@app.route("/api/admin/tournaments/<int:tid>", methods=["PUT", "PATCH"])
def api_admin_tournaments_update(tid: int):
    err = _require_admin_api()
    if err:
        return err
    store = get_tournaments()
    store.ensure_seeded(_default_tournaments_seed())
    ok, msg, record = store.update(tid, body())
    status = 200 if ok else (404 if msg == "Turnamen tidak ditemukan." else 400)
    return jsonify({"ok": ok, "message": msg, "item": record}), status


@app.route("/api/admin/news", methods=["GET"])
def api_admin_news_list():
    err = _require_admin_api()
    if err:
        return err
    return jsonify({"ok": True, "items": get_news().get_all(NEWS_ARTICLES)})


@app.route("/api/admin/news", methods=["POST"])
def api_admin_news_create():
    err = _require_admin_api()
    if err:
        return err
    store = get_news()
    store.ensure_seeded(NEWS_ARTICLES)
    ok, msg, record = store.create(body())
    return jsonify({"ok": ok, "message": msg, "item": record}), (201 if ok else 400)


@app.route("/api/admin/news/<int:nid>", methods=["PUT", "PATCH"])
def api_admin_news_update(nid: int):
    err = _require_admin_api()
    if err:
        return err
    store = get_news()
    store.ensure_seeded(NEWS_ARTICLES)
    ok, msg, record = store.update(nid, body())
    status = 200 if ok else (404 if msg == "Berita tidak ditemukan." else 400)
    return jsonify({"ok": ok, "message": msg, "item": record}), status


# ============================================================
# FEATURE ROUTES (IMK PROTOTYPES - ALL REQUIRE LOGIN)
# ============================================================
@app.route("/news/<slug>")
@login_required
def news_detail(slug):
    article = get_news().get_by_slug(slug, NEWS_ARTICLES) or NEWS_ARTICLES.get(slug)
    if not article:
        flash("Artikel berita tidak ditemukan.", "warn")
        return redirect(url_for("home"))
    return render_template("news.html", article=article)


@app.route("/matches")
@login_required
def matches():
    active_tab = request.args.get("tab", "upcoming").lower()
    return render_template(
        "matches.html",
        active_tab=active_tab,
        upcoming_matches=UPCOMING_MATCHES_LIST,
        result_matches=RESULT_MATCHES_LIST
    )


@app.route("/match/<match_id>")
@login_required
def match_detail(match_id):
    match_data = DETAILED_MATCH_T1_PRX
    return render_template("match_detail.html", match=match_data)


@app.route("/watch")
@login_required
def watch():
    match_id = request.args.get("id", "").strip()
    watch_data = get_watch_match(match_id)
    room_id = watch_data.get("id") or LIVE_WATCH_MATCH["id"]
    chat_messages = get_chat().get_messages(match_id=room_id)
    return render_template("watch.html", watch_data=watch_data, chat_messages=chat_messages)


@app.route("/stats")
@login_required
def stats():
    event_series = request.args.get("event_series", "").strip()
    region = request.args.get("region", "").strip()
    min_rnds = request.args.get("min_rnds", "").strip()
    min_rating = request.args.get("min_rating", "").strip()
    agent = request.args.get("agent", "").strip()
    map_choice = request.args.get("map", "All").strip()
    timespan = request.args.get("timespan", "Past 60 Days").strip()

    players = list(STATS_PLAYERS_DATA)
    applied = False

    if min_rnds and min_rnds.isdigit():
        players = [p for p in players if p["rnd"] >= int(min_rnds)]
        applied = True
    if min_rating:
        try:
            m_rat = float(min_rating)
            players = [p for p in players if p["rating"] >= m_rat]
            applied = True
        except ValueError:
            pass
    if agent and agent.lower() != "all":
        players = [p for p in players if any(agent.lower() in a.lower() for a in p["agents"])]
        applied = True

    filters = {
        "event_series": event_series,
        "region": region,
        "min_rnds": min_rnds,
        "min_rating": min_rating,
        "agent": agent,
        "map": map_choice,
        "timespan": timespan,
        "applied": applied
    }
    return render_template("stats.html", players=players, filters=filters)


@app.route("/tournament/masters-santiago")
@app.route("/tournament/master-santiago")
@login_required
def tournament_santiago():
    sec = request.args.get("section", "overview").lower()
    sub = request.args.get("sub", "playoffs").lower()
    return render_template(
        "tournament.html",
        tourney=MASTER_SANTIAGO_DATA,
        active_section=sec,
        active_sub=sub
    )


@app.route("/tournament/cn-stage-1")
@login_required
def tournament_cn():
    return render_template("tournament_cn.html")


@app.route("/api/pickem/save", methods=["POST"])
@login_required
def api_save_pickem():
    user = session.get("user") or "Guest"
    picks = body()
    if not picks or len(picks) > 20 or not all(
        isinstance(k, str) and isinstance(v, str) and len(v) <= 50 for k, v in picks.items()
    ):
        return jsonify({"ok": False, "message": "Data Pick'em tidak valid."}), 400
    get_pickem().save_user_pickem(user, picks)
    return jsonify({"ok": True, "message": "Pick'em berhasil disimpan!"})


@app.route("/forum")
@login_required
def forum():
    q = request.args.get("q", "").strip()
    threads = get_forum().get_all(q)
    return render_template("forum.html", threads=threads, search_query=q)


@app.route("/forum/<thread_id>")
@login_required
def forum_thread(thread_id):
    t = get_forum().get_thread(thread_id)
    if not t:
        flash("Thread diskusi tidak ditemukan.", "warn")
        return redirect(url_for("forum"))
    return render_template("forum_thread.html", thread=t)


@app.route("/forum/new", methods=["GET", "POST"])
@login_required
def forum_new():
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        content = request.form.get("content", "").strip()
        author = session.get("user") or "Guest"
        if not title or not content:
            flash("Judul dan isi tulisan wajib diisi.", "warn")
        else:
            new_t = get_forum().create_thread(title, content, author)
            flash("Thread diskusi berhasil dipublikasikan!", "ok")
            return redirect(url_for("forum_thread", thread_id=new_t["id"]))
    return render_template("forum_new.html")


@app.route("/forum/<thread_id>/reply", methods=["POST"])
@login_required
def forum_reply(thread_id):
    comment = request.form.get("comment", "").strip()
    author = session.get("user") or "Guest"
    if not comment:
        flash("Komentar tidak boleh kosong.", "warn")
    elif get_forum().add_comment(thread_id, author, comment):
        flash("Balasan berhasil dikirim.", "ok")
    else:
        flash("Thread diskusi tidak ditemukan.", "error")
        return redirect(url_for("forum"))
    return redirect(url_for("forum_thread", thread_id=thread_id))


@app.route("/team/prx")
@app.route("/team/paper-rex")
@login_required
def team_prx():
    return render_template("team.html", team=TEAM_PAPER_REX)


@app.route("/player/f0rsaken")
@login_required
def player_f0rsaken():
    return render_template("player.html", player=PLAYER_F0RSAKEN)


_TEAM_CANONICAL_NAMES: dict[str, str] = {
    "AG": "All Gamers",
    "AKA": "AKA HERO",
    "AZR": "Azure GC",
    "BAR": "Barça eSports",
    "BBL": "BBL Esports",
    "BLG": "BiliBili Gaming",
    "C9": "Cloud 9",
    "CGN": "CGN Esports",
    "DFM": "DetonatioN FocusMe",
    "DIV1": "Division One",
    "DNS": "DNSTY",
    "DRG": "Dragon Ranger Gaming",
    "DRX": "DRX",
    "EDG": "EDward Gaming",
    "EG": "Evil Geniuses",
    "EGA": "Evil Geniuses Academy",
    "F9": "F9 EICAR",
    "FF": "Fire Flux Esports",
    "FKS": "FOKUS",
    "FLC": "Team Falcons Vega",
    "FNC": "FNATIC",
    "FPX": "FunPlus Phoenix",
    "FS": "FULL SENSE",
    "GEN": "Gen.G Esports",
    "HGE": "HGE Esport",
    "INS": "Insomnia",
    "IVY": "IVY",
    "KRU": "KRÜ BLAZE",
    "KRÜ": "KRÜ BLAZE",
    "LEV": "Leviatán",
    "LPQ": "Lost Puppies Quackers",
    "M80": "M80",
    "MIBR": "MIBR GC",
    "NBG": "Nightblood Gaming",
    "NOV": "NOVO Esports",
    "NRG": "NRG",
    "NUX": "Nuxeria Esport",
    "OLM": "Olimpo Gold",
    "OTK": "Otakar Esports",
    "PAY": "Paysandu Esports",
    "PGN": "Pigeons",
    "PRX": "Paper Rex",
    "QOR": "QoR",
    "RBN": "REBORN",
    "RBT": "Ramboot Club",
    "RDL": "RIDDLE ORDER",
    "REM": "Remo Esports",
    "RGN": "REIGNITE FOXX",
    "ROSE": "ROSE",
    "RRQ": "Rex Regum Qeon",
    "RZN": "RIZON",
    "SEN": "Sentinels",
    "SRB": "Shopify Rebellion Black",
    "SRG": "Shopify Rebellion Gold",
    "T1": "T1",
    "TE": "Trace Esports",
    "TEC": "Titan Esports Club",
    "TL": "Team Liquid",
    "TLB": "Team Liquid Brazil",
    "TRN": "TRENTITAS",
    "TYL": "TYLOO",
    "UND": "Underhounds",
    "VIT": "Team Vitality",
    "VKS": "Vivo Keyd Stars",
    "WEC": "WEC C",
    "WOL": "Wolves Esports",
    "XLG": "XLG Esports",
}

_TEAM_ALIASES: dict[str, list[str]] = {
    "PRX": ["pe er", "peerek", "perx", "pprx", "pe er eks", "perek", "paperrex"],
    "BLG": ["bilibili", "bili bili"],
    "TL": ["liquid"],
    "TLB": ["liquid brazil"],
    "C9": ["cloud9"],
    "RRQ": ["rex regum"],
    "FNC": ["fnatic"],
    "GEN": ["gen.g", "geng"],
    "KRÜ": ["kru", "kru blaze"],
    "BAR": ["barca", "fc barcelona"],
    "VKS": ["keyd stars", "vivo keyd"],
    "FPX": ["funplus"],
    "LEV": ["leviatan"],
}


def _norm_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value or "")
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^a-z0-9]+", " ", stripped.lower()).strip()
    return cleaned


def _compact_text(value: str) -> str:
    return _norm_text(value).replace(" ", "")


def _build_search_index() -> list[dict]:
    items: list[dict] = []
    santiago_codes = {t["code"] for t in MASTER_SANTIAGO_DATA["playoffs"]["participating"]}
    santiago_codes.update({"LEV", "TE", "XLG", "BBL"})

    # 1. Seluruh Tim (hindari duplikat KRU/KRÜ)
    seen_codes: set[str] = set()
    for code, name in _TEAM_CANONICAL_NAMES.items():
        canon_code = "KRÜ" if code == "KRU" else code
        if canon_code in seen_codes:
            continue
        seen_codes.add(canon_code)
        if canon_code == "PRX":
            team_url = url_for("team_prx")
            desc = "Tim esports profesional VCT Pacific, berbasis di Singapura."
        elif canon_code == "T1":
            team_url = url_for("match_detail", match_id="t1-vs-prx")
            desc = "Tim esports VCT Pacific (Master Santiago 2026)."
        elif canon_code in santiago_codes:
            team_url = url_for("tournament_santiago")
            desc = f"Tim peserta Master Santiago 2026 ({canon_code})."
        else:
            team_url = url_for("matches")
            desc = f"Tim esports Valorant ({canon_code}) — lihat jadwal & hasil pertandingan."

        aliases = list(_TEAM_ALIASES.get(canon_code, []))
        if canon_code == "KRÜ":
            aliases.append("KRU")
        items.append({
            "kind": "team",
            "title": name,
            "code": canon_code,
            "url": team_url,
            "description": desc,
            "terms": [name, canon_code, *aliases],
            "priority": 10,
        })

    # 2. Upcoming & Live Matches (portal_data.UPCOMING_MATCHES_LIST)
    for m in UPCOMING_MATCHES_LIST:
        status_label = "LIVE" if m.get("status_type") == "live" else m.get("status_text", "Upcoming")
        items.append({
            "kind": "upcoming_match",
            "title": f"{m['team_a']} vs {m['team_b']} ({status_label})",
            "code": m.get("team_a_code", "VS"),
            "url": url_for("watch", id=m["id"]),
            "description": f"{m.get('tournament_name', '')} • {m.get('tournament_stage', '')} • {m.get('time', '')} WIB",
            "terms": [
                m["team_a"], m.get("team_a_code", ""),
                m["team_b"], m.get("team_b_code", ""),
                m.get("tournament_name", ""), m.get("tournament_stage", ""),
                "upcoming match", "live match", status_label,
            ],
            "priority": 9,
        })

    # 3. Home Upcoming Matches (app.MATCHES)
    for a, b, d in MATCHES:
        name_a = _TEAM_CANONICAL_NAMES.get(a, a)
        name_b = _TEAM_CANONICAL_NAMES.get(b, b)
        items.append({
            "kind": "upcoming_match",
            "title": f"{name_a} vs {name_b} ({d})",
            "code": a,
            "url": url_for("matches"),
            "description": f"Upcoming Match • {a} vs {b} • {d}",
            "terms": [name_a, a, name_b, b, d, "upcoming match"],
            "priority": 8,
        })

    # 4. Result Matches
    for m in RESULT_MATCHES_LIST:
        items.append({
            "kind": "result_match",
            "title": f"{m['team_a']} {m['score_a']} - {m['score_b']} {m['team_b']}",
            "code": m.get("team_a_code", "RES"),
            "url": url_for("match_detail", match_id="t1-vs-prx"),
            "description": f"Result • {m.get('tournament_name', '')} • {m.get('tournament_stage', '')}",
            "terms": [
                m["team_a"], m.get("team_a_code", ""),
                m["team_b"], m.get("team_b_code", ""),
                m.get("tournament_name", ""), "result match",
            ],
            "priority": 6,
        })

    # 5. Tournaments
    items.append({
        "kind": "tournament",
        "title": "Master Santiago 2026",
        "code": "MS",
        "url": url_for("tournament_santiago"),
        "description": "Turnamen internasional VCT Masters Santiago 2026 (10-29 March 2026).",
        "terms": ["Master Santiago 2026", "Masters Santiago", "MS"],
        "priority": 8,
    })
    items.append({
        "kind": "tournament",
        "title": "VCT China Stage 1",
        "code": "CN",
        "url": url_for("tournament_cn"),
        "description": "Turnamen regional VCT China Stage 1 2026.",
        "terms": ["VCT China Stage 1", "CN Stage 1", "China"],
        "priority": 8,
    })

    # 6. Players
    items.append({
        "kind": "player",
        "title": "f0rsakeN (Jason Susanto)",
        "code": "PRX",
        "url": url_for("player_f0rsaken"),
        "description": "Pro player fleksibel Paper Rex asal Indonesia.",
        "terms": ["f0rsakeN", "forsaken", "Jason Susanto", "Paper Rex", "PRX"],
        "priority": 8,
    })
    for p in STATS_PLAYERS_DATA:
        p_url = url_for("team_prx") if p["team"] == "PRX" else url_for("stats")
        items.append({
            "kind": "player",
            "title": f"{p['player']} ({p['team']})",
            "code": p["team"],
            "url": p_url,
            "description": f"Player Stats • Rating {p['rating']} • ACS {p['acs']} • Agents: {', '.join(p['agents'])}",
            "terms": [p["player"], p["team"], *p["agents"]],
            "priority": 5,
        })

    # 7. News Articles
    for slug, art in NEWS_ARTICLES.items():
        items.append({
            "kind": "news",
            "title": art["title"],
            "code": "NEWS",
            "url": url_for("news_detail", slug=slug),
            "description": art.get("summary", ""),
            "terms": [art["title"], art.get("badge", ""), slug.replace("-", " ")],
            "priority": 6,
        })

    return items


def _score_direct_match(q_norm: str, q_compact: str, q_tokens: list[str], item: dict) -> int:
    best = 0
    for term in item["terms"]:
        t_norm = _norm_text(term)
        t_compact = t_norm.replace(" ", "")
        if not t_norm:
            continue
        if q_norm == t_norm or q_compact == t_compact:
            best = max(best, 100)
        elif t_norm.startswith(q_norm) or t_compact.startswith(q_compact):
            best = max(best, 88)
        elif len(q_compact) >= 3 and (q_norm in t_norm or q_compact in t_compact):
            best = max(best, 76)
        elif q_norm in t_norm.split():
            best = max(best, 80)

    if len(q_tokens) > 1:
        combined = " ".join(_norm_text(t) for t in item["terms"])
        if all(tok in combined for tok in q_tokens):
            best = max(best, 72)

    return best


def _find_fuzzy_term(q_norm: str, q_compact: str, q_tokens: list[str], index: list[dict]) -> tuple[str | None, float]:
    if len(q_compact) < 2:
        return None, 0.0

    best_term = None
    best_score = 0.0

    # Prioritaskan kandidat dari nama tim, kode tim, alias, turnamen, dan pemain
    for item in index:
        if item["kind"] not in ("team", "tournament", "player"):
            continue
        display_term = item["terms"][0]
        for term in item["terms"]:
            t_norm = _norm_text(term)
            t_compact = t_norm.replace(" ", "")
            if not t_compact:
                continue
            r_norm = SequenceMatcher(None, q_norm, t_norm).ratio()
            r_compact = SequenceMatcher(None, q_compact, t_compact).ratio()
            r_word = max(
                (SequenceMatcher(None, qt, tw).ratio() for qt in q_tokens for tw in t_norm.split()),
                default=0.0,
            )
            score = max(r_norm, r_compact, r_word * 0.94)
            if q_compact[0] == t_compact[0] and abs(len(q_compact) - len(t_compact)) <= 2:
                score += 0.06
            if score > best_score:
                best_score = score
                best_term = display_term

    return best_term, best_score


def _search_portal(query: str) -> tuple[list[dict], str | None, str | None]:
    """Cari seluruh tim, upcoming matches, turnamen, pemain, berita dengan auto-fix typo."""
    q_norm = _norm_text(query)
    q_compact = q_norm.replace(" ", "")
    if not q_compact:
        return [], None, None

    q_tokens = q_norm.split()
    index = _build_search_index()

    def run_direct(qn: str, qc: str, qtok: list[str]) -> list[dict]:
        scored = []
        for item in index:
            s = _score_direct_match(qn, qc, qtok, item)
            if s > 0:
                scored.append((s, item["priority"], item))
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        seen_urls: set[tuple[str, str]] = set()
        out: list[dict] = []
        for _, _, it in scored:
            dedup_key = (it["title"], it["url"])
            if dedup_key in seen_urls:
                continue
            seen_urls.add(dedup_key)
            out.append({
                "title": it["title"],
                "code": it["code"],
                "url": it["url"],
                "description": it["description"],
            })
            if len(out) >= 20:
                break
        return out

    results = run_direct(q_norm, q_compact, q_tokens)
    if results:
        return results, None, None

    # Tahap 2: Fuzzy / Typo Auto-Fix
    fuzzy_term, fuzzy_score = _find_fuzzy_term(q_norm, q_compact, q_tokens, index)
    if fuzzy_term and fuzzy_score >= 0.68:
        fn = _norm_text(fuzzy_term)
        fixed_results = run_direct(fn, fn.replace(" ", ""), fn.split())
        if fixed_results:
            return fixed_results, None, fuzzy_term

    if fuzzy_term and fuzzy_score >= 0.48:
        return [], fuzzy_term, None

    return [], None, None


@app.route("/search")
@login_required
def search():
    q = request.args.get("q", "").strip()
    results, suggestion, corrected_query = _search_portal(q)
    return render_template(
        "search.html",
        query=q,
        results=results,
        suggestion=suggestion,
        corrected_query=corrected_query,
    )


# ------------------------------------------------------------------ API (wajib login + CSRF)
def api_user():
    user = session.get("user")
    if not user:
        return None, (jsonify({"ok": False, "message": "Belum login."}), 401)
    return user, None


def body() -> dict:
    d = request.get_json(silent=True)
    return d if isinstance(d, dict) else {}


def text(d: dict, k: str, default: str = "") -> str:
    v = d.get(k, default)
    return v if isinstance(v, str) else default


@app.route("/api/profile", methods=["GET"])
def api_profile():
    user, err = api_user()
    if err:
        return err
    prof = get_store().get_user(user)
    if not prof:
        return jsonify({"ok": False, "message": "Akun tidak ditemukan."}), 404
    return jsonify({"ok": True, **prof})


def _check_password(user: str, pwd: str):
    key = f"{client_ip()}|{user.lower()}"
    wait = PASSWORD_FAIL.wait(key)
    if wait:
        return False, (jsonify({"ok": False, "message": f"Terlalu banyak percobaan. Coba lagi dalam {minutes(wait)} menit."}), 429)
    if not get_store().authenticate(user, pwd):
        PASSWORD_FAIL.hit(key)
        return False, (jsonify({"ok": False, "message": "Password salah."}), 403)
    PASSWORD_FAIL.reset(key)
    refresh_session_sig()
    return True, None


@app.route("/api/profile/update", methods=["POST"])
def api_profile_update():
    user, err = api_user()
    if err:
        return err
    d = body()
    email, team, pwd = text(d, "email").strip(), text(d, "favorite_team", "None"), text(d, "password")
    if not pwd:
        return jsonify({"ok": False, "message": "Masukkan password Anda untuk konfirmasi perubahan."}), 400
    if team not in TEAMS:
        return jsonify({"ok": False, "message": "Tim favorit tidak valid."}), 400
    ok, err = _check_password(user, pwd)
    if not ok:
        return err
    ok, msg = get_store().update_profile(user, email, team)
    return jsonify({"ok": ok, "message": msg}), (200 if ok else 400)


@app.route("/api/profile/password", methods=["POST"])
def api_profile_password():
    user, err = api_user()
    if err:
        return err
    d = body()
    old, new, conf = text(d, "old"), text(d, "new"), text(d, "confirm")
    if not (old and new and conf):
        return jsonify({"ok": False, "message": "Semua kolom wajib diisi."}), 400
    if not MIN_PASSWORD_LEN <= len(new) <= MAX_PASSWORD_LEN:
        return jsonify({"ok": False, "message": f"Password baru harus {MIN_PASSWORD_LEN}-{MAX_PASSWORD_LEN} karakter."}), 400
    if new != conf:
        return jsonify({"ok": False, "message": "Konfirmasi password baru tidak sama."}), 400
    ok, err = _check_password(user, old)
    if not ok:
        return err
    ok, msg = get_store().change_password(user, old, new)
    if ok:
        refresh_session_sig()
    return jsonify({"ok": ok, "message": msg}), (200 if ok else 400)


@app.route("/api/messages", methods=["GET"])
def api_messages():
    user, err = api_user()
    if err:
        return err
    msgs = get_msgs().get_messages(user)
    return jsonify({"ok": True, "messages": msgs, "unread": sum(1 for m in msgs if not m.get("read"))})


@app.route("/api/messages/read-all", methods=["POST"])
def api_messages_read_all():
    user, err = api_user()
    if err:
        return err
    get_msgs().mark_all_as_read(user)
    return jsonify({"ok": True})


@app.route("/api/messages/<msg_id>/read", methods=["POST"])
def api_message_read(msg_id):
    user, err = api_user()
    if err:
        return err
    read = body().get("read", True)
    ok = get_msgs().set_read(user, msg_id, bool(read))
    return jsonify({"ok": ok, "message": "" if ok else "Pesan tidak ditemukan."}), (200 if ok else 404)


@app.route("/api/messages/<msg_id>", methods=["DELETE"])
def api_message_delete(msg_id):
    user, err = api_user()
    if err:
        return err
    ok = get_msgs().delete_message(user, msg_id)
    return jsonify({"ok": ok, "message": "" if ok else "Pesan tidak ditemukan."}), (200 if ok else 404)


@app.route("/api/chat/messages", methods=["GET"])
def api_chat_messages():
    user, err = api_user()
    if err:
        return err
    match_id = request.args.get("match_id", "").strip() or None
    since_id = request.args.get("since", "").strip() or None
    msgs = get_chat().get_messages(match_id=match_id, since_id=since_id)
    return jsonify({"ok": True, "messages": msgs})


@app.route("/api/chat/send", methods=["POST"])
def api_chat_send():
    user, err = api_user()
    if err:
        return err
    d = body()
    match_id = text(d, "match_id").strip() or None
    msg_text = text(d, "msg").strip()
    if not msg_text:
        return jsonify({"ok": False, "message": "Pesan tidak boleh kosong."}), 400
    if len(msg_text) > 300:
        return jsonify({"ok": False, "message": "Pesan maksimal 300 karakter."}), 400
    try:
        new_msg = get_chat().add_message(sender=user, msg=msg_text, match_id=match_id)
        return jsonify({"ok": True, "message": new_msg})
    except Exception:
        return jsonify({"ok": False, "message": "Gagal menyimpan pesan."}), 500


if __name__ == "__main__":
    app.run(host="127.0.0.1", debug=os.environ.get("FLASK_DEBUG") == "1")
