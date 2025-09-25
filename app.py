import os, sys, csv, re, sqlite3, threading, time
from datetime import datetime
from pathlib import Path
import subprocess

import tkinter as tk
from tkinter import ttk, filedialog, messagebox


# ---------------------------
# Small, fast, single-file app
# ---------------------------
APP_NAME = "Logs Tracker & Analyzer"

def get_db_file() -> str:
    try:
        if getattr(sys, 'frozen', False):
            base = os.environ.get('LOCALAPPDATA') or os.environ.get('APPDATA') or str(Path.home())
            appdir = Path(base) / 'LTA-Project'
            appdir.mkdir(parents=True, exist_ok=True)
            return str(appdir / 'lta_history.sqlite3')
    except Exception:
        pass
    return str(Path(__file__).with_name('lta_history.sqlite3'))

DB_FILE = get_db_file()
SCRIPT_NAME = Path(__file__).stem
ALLOWED_EXTS = {".txt", ".csv"}

def get_web_dir() -> Path:
    # Resolve to bundled path when frozen by PyInstaller
    try:
        if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
            p = Path(getattr(sys, '_MEIPASS')) / 'web'
            return p
    except Exception:
        pass
    return Path(__file__).with_name('web')

WEB_DIR = get_web_dir()

# Optional HTML/CSS UI via native webview (pywebview)
try:
    import webview  # type: ignore
    WEBVIEW_AVAILABLE = True
except Exception:
    webview = None
    WEBVIEW_AVAILABLE = False


def try_open(path, modes=("utf-8", "utf-8-sig", "cp1252", "latin-1")):
    for enc in modes:
        try:
            return open(path, "r", encoding=enc, errors="strict"), enc
        except Exception as e:
            _ = e
    # final fallback (no encoding assumptions)
    return open(path, "rb"), "binary"


# --- Heuristics for row classification ---
SUCCESS_WORDS = {"success", "ok", "completed", "passed", "done"}
FAIL_WORDS = {"fail", "failed", "error", "fatal", "exception", "panic"}
WARN_WORDS = {"warn", "warning", "skipped", "skip"}

HEADER_STATUS_CANDIDATES = {
    "status", "result", "outcome", "state", "level", "severity", "type"
}

NEGATION_PATTERNS = [
    re.compile(r"\bno\s+error\b", re.I),
    re.compile(r"\berrors?\s*:\s*0\b", re.I),
]

CONTEXT_EXCLUDES = [
    re.compile(r"\b(error|warning|fail)\s*(count|counter|column|header|field|schema|name|type)s?\b", re.I),
    re.compile(r"\bcolumn\s+['\"]?(error|warning|fail)['\"]?\b", re.I),
]

TS_PREFIX = re.compile(r"^\s*(\d{4}[-/]\d{2}[-/]\d{2}[ T]\d{2}:\d{2}:\d{2}(?:,\d{3})?|\d{2}[:.]\d{2}[:.]\d{2})\s*[-|:]?\s*", re.I)

# Count patterns like "Errors count : 535", "Warnings count: 10", "Skipped modules count : 0"
COUNT_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\berrors?\s*(?:count)?\s*[:=]\s*(\d+)", re.I), "FAILED"),
    (re.compile(r"\bfail(?:ures?)?\s*(?:count)?\s*[:=]\s*(\d+)", re.I), "FAILED"),
    (re.compile(r"\bwarnings?\s*(?:count)?\s*[:=]\s*(\d+)", re.I), "SKIPPED/WARNING"),
    (re.compile(r"\bskipp?ed(?:\s*modules)?\s*(?:count)?\s*[:=]\s*(\d+)", re.I), "SKIPPED/WARNING"),
    (re.compile(r"\bsuccess(?:es)?\s*(?:count)?\s*[:=]\s*(\d+)", re.I), "SUCCESS"),
]


def normalize_token(tok: str) -> str:
    t = tok.strip().lower()
    if t in {"warn"}:
        t = "warning"
    if t in {"fail"}:
        t = "failed"
    return t


def classify_text_line(line: str) -> str | None:
    s = line.strip()
    if not s:
        return None

    low = s.lower()
    # Quick exclusions
    for rx in NEGATION_PATTERNS:
        if rx.search(low):
            return None
    for rx in CONTEXT_EXCLUDES:
        if rx.search(low):
            return None

    # Remove common timestamp or prefix noise
    s0 = TS_PREFIX.sub("", s)
    # Accept bracketed level at start
    m = re.match(r"^\s*\[(success|ok|completed|passed|done|fail(?:ed)?|error|fatal|exception|panic|warn(?:ing)?|skipp?ed)\]\b", s0, re.I)
    if m:
        t = normalize_token(m.group(1))
        if t in SUCCESS_WORDS:
            return "SUCCESS"
        if t in FAIL_WORDS:
            return "FAILED"
        if t in WARN_WORDS or t in {"warning", "skipped", "skip"}:
            return "SKIPPED/WARNING"
        return None

    # Accept leading level tokens
    m = re.match(r"^\s*(success|ok|completed|passed|done|fail(?:ed)?|error|fatal|exception|panic|warn(?:ing)?|skipp?ed)\b", s0, re.I)
    if m:
        t = normalize_token(m.group(1))
        if t in SUCCESS_WORDS:
            return "SUCCESS"
        if t in FAIL_WORDS:
            return "FAILED"
        if t in WARN_WORDS or t in {"warning", "skipped", "skip"}:
            return "SKIPPED/WARNING"

    # Accept delimiter-prefixed early-in-line levels like ": ERROR -", ") WARNING ", "] OK"
    m = re.match(r"^[^A-Za-z0-9]{0,4}\s*(success|ok|completed|passed|done|fail(?:ed)?|error|fatal|exception|panic|warn(?:ing)?|skipp?ed)\b", s0, re.I)
    if m:
        t = normalize_token(m.group(1))
        if t in SUCCESS_WORDS:
            return "SUCCESS"
        if t in FAIL_WORDS:
            return "FAILED"
        if t in WARN_WORDS or t in {"warning", "skipped", "skip"}:
            return "SKIPPED/WARNING"

    return None

def classify_count_line(line: str) -> str | None:
    """Classify count summary lines like 'Errors count: 5'. Returns None for zero values to keep them uncolored."""
    s = (line or "").strip()
    if not s:
        return None
    for rx, kind in COUNT_PATTERNS:
        m = rx.search(s)
        if m:
            try:
                n = int(m.group(1))
            except Exception:
                n = 0
            if n > 0:
                return kind
            return None
    return None


def classify_csv_row(headers: list[str], row_values: list[str]) -> str | None:
    # Prefer explicit status-like columns
    idx = -1
    for i, h in enumerate(headers):
        if h is None: continue
        if h.strip().lower() in HEADER_STATUS_CANDIDATES:
            idx = i
            break
    if idx >= 0 and idx < len(row_values):
        v = (row_values[idx] or "").strip().lower()
        if v in SUCCESS_WORDS: return "SUCCESS"
        if v in FAIL_WORDS or v in {"fail", "failed"}: return "FAILED"
        if v in WARN_WORDS or v in {"warning", "skipped", "skip"}: return "SKIPPED/WARNING"
    # Fallback: scan each field for a strong leading token (rare in CSV)
    for cell in row_values:
        if not cell: continue
        t = classify_text_line(str(cell))
        if t: return t
    return None


def analyze_file(path: str) -> dict:
    ext = Path(path).suffix.lower()
    success = failed = skipped = total = 0

    if ext == ".csv":
        f, enc = try_open(path)
        with f:
            try:
                if enc == "binary":
                    content = f.read()
                    text = content.decode("utf-8", errors="ignore")
                else:
                    text = f.read()
            except Exception:
                text = ""
        sniffer = csv.Sniffer()
        try:
            dialect = sniffer.sniff(text.splitlines()[0] + "\n" + (text.splitlines()[1] if len(text.splitlines())>1 else ","))
        except Exception:
            dialect = csv.excel
        reader = csv.reader(text.splitlines(), dialect)
        try:
            headers = next(reader)
        except StopIteration:
            headers = []
        for row in reader:
            if not row: continue
            total += 1
            t = classify_csv_row(headers, row)
            if t == "SUCCESS": success += 1
            elif t == "FAILED": failed += 1
            elif t == "SKIPPED/WARNING": skipped += 1
    elif ext == ".txt":
        f, enc = try_open(path)
        with f:
            for raw in f:
                try:
                    line = raw if isinstance(raw, str) else raw.decode("utf-8", errors="ignore")
                except Exception:
                    line = str(raw)
                line_s = line.strip()
                if not line_s:
                    continue
                # Always count physical line once
                total += 1
                # Check count patterns; add weighted type counts,
                # but do not affect total
                matched = False
                for rx, kind in COUNT_PATTERNS:
                    m = rx.search(line_s)
                    if m:
                        try:
                            n = int(m.group(1))
                        except Exception:
                            n = 0
                        if n > 0:
                            total += n
                            if kind == "SUCCESS":
                                success += n
                            elif kind == "FAILED":
                                failed += n
                            else:
                                skipped += n
                        matched = True
                        break
                if matched:
                    continue
                # Regular single-line classification
                # (adds 1 to corresponding type)
                t = classify_text_line(line_s)
                if t == "SUCCESS":
                    success += 1
                elif t == "FAILED":
                    failed += 1
                elif t == "SKIPPED/WARNING":
                    skipped += 1
    else:
        return {"total": 0, "success": 0, "failed": 0, "skipped": 0}

    return {"total": total, "success": success, "failed": failed, "skipped": skipped}


# --- Debug logging ---
def log(msg: str):
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{ts}] {msg}")

# removed background headless logging


# --- SQLite persistence (sessions + files) ---
def db_init():
        log("DB init")
        con = sqlite3.connect(DB_FILE)
        try:
                con.execute("PRAGMA journal_mode=WAL;")
                con.execute(
                        """
                        CREATE TABLE IF NOT EXISTS sessions(
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            started_at TEXT NOT NULL,
                            source_dir TEXT,
                            success_dir TEXT,
                            date_from TEXT,
                            date_to TEXT
                        );
                        """
                )
                con.execute(
                        """
                        CREATE TABLE IF NOT EXISTS files(
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            session_id INTEGER NOT NULL,
                            original_path TEXT NOT NULL,
                            modified_time TEXT,
                            ext TEXT,
                            rows_total INTEGER,
                            success_count INTEGER,
                            failed_count INTEGER,
                            skipped_count INTEGER,
                            overall_status TEXT,
                            FOREIGN KEY(session_id) REFERENCES sessions(id)
                        );
                        """
                )
                # Automatic mode configuration
                con.execute(
                        """
                        CREATE TABLE IF NOT EXISTS auto_config(
                            id INTEGER PRIMARY KEY CHECK (id=1),
                            out_dir TEXT,
                            created_at TEXT
                        );
                        """
                )
                con.execute(
                        """
                        CREATE TABLE IF NOT EXISTS auto_sources(
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            path TEXT UNIQUE,
                            last_seen REAL,
                            active INTEGER DEFAULT 1
                        );
                        """
                )
                con.execute(
                        """
                        CREATE TABLE IF NOT EXISTS auto_control(
                            k TEXT PRIMARY KEY,
                            v TEXT
                        );
                        """
                )
                # App settings (e.g., close dialog preference)
                con.execute(
                        """
                        CREATE TABLE IF NOT EXISTS settings(
                            key TEXT PRIMARY KEY,
                            value TEXT
                        );
                        """
                )
                con.commit()
        finally:
                con.close()


def db_start_session(source_dir: str, success_dir: str, dfrom: str | None, dto: str | None) -> int:
    log(f"Start session src='{source_dir}' success='{success_dir}' from='{dfrom}' to='{dto}'")
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.execute(
        "INSERT INTO sessions(started_at, source_dir, success_dir, date_from, date_to) VALUES(?,?,?,?,?)",
        (datetime.now().isoformat(timespec="seconds"), source_dir, success_dir, dfrom, dto),
    )
    sid = cur.lastrowid
    con.commit()
    con.close()
    return sid


def db_add_file(session_id: int, original_path: str, mtime: float, ext: str, stats: dict):
    log(f"Add file session={session_id} path='{original_path}' ext='{ext}' stats={stats}")
    overall = (
        "SUCCESS" if stats.get("failed", 0) == 0 and stats.get("skipped", 0) == 0 and stats.get("total", 0) > 0 else
        ("FAILED" if stats.get("failed", 0) > 0 else ("SKIPPED/WARNING" if stats.get("skipped", 0) > 0 else "UNKNOWN"))
    )
    con = sqlite3.connect(DB_FILE)
    con.execute(
        """
        INSERT INTO files(session_id, original_path, modified_time, ext, rows_total, success_count, failed_count, skipped_count, overall_status)
        VALUES(?,?,?,?,?,?,?,?,?)
        """,
        (
            session_id, original_path, datetime.fromtimestamp(mtime).isoformat(timespec="seconds"), ext,
            stats.get("total", 0), stats.get("success", 0), stats.get("failed", 0), stats.get("skipped", 0), overall,
        ),
    )
    con.commit()
    con.close()


def db_get_history():
    log("Fetch history")
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    cur.execute(
        """
    SELECT s.id, s.started_at, s.source_dir, s.success_dir, s.date_from, s.date_to,
               COUNT(f.id), COALESCE(SUM(f.rows_total),0), COALESCE(SUM(f.success_count),0), COALESCE(SUM(f.failed_count),0), COALESCE(SUM(f.skipped_count),0)
        FROM sessions s LEFT JOIN files f ON s.id=f.session_id
        GROUP BY s.id
        ORDER BY s.id DESC
        """
    )
    sessions = cur.fetchall()
    files_by_session = {}
    for sid, *_ in sessions:
        cur.execute(
            (
                "SELECT id, original_path, modified_time, ext, rows_total, "
                "success_count, failed_count, skipped_count, overall_status "
                "FROM files WHERE session_id=? ORDER BY id DESC"
            ),
            (sid,),
        )
        files_by_session[sid] = cur.fetchall()
    con.close()
    return sessions, files_by_session


def db_clear():
    log("Clear DB: remove file and create zero-byte placeholder")
    try:
        # Close any existing connections implicitly by not holding globals
        if os.path.exists(DB_FILE):
            os.remove(DB_FILE)
        # Create a zero-byte placeholder so Explorer shows 0KB
        open(DB_FILE, 'wb').close()
    except Exception as e:
        log(f"db_clear error: {e}")


# --- Settings helpers ---
def settings_get(key: str, default: str | None = None) -> str | None:
    try:
        con = sqlite3.connect(DB_FILE)
        cur = con.cursor()
        cur.execute("SELECT value FROM settings WHERE key=?", (key,))
        r = cur.fetchone()
        con.close()
        if r and r[0] is not None:
            return str(r[0])
    except Exception:
        return default
    return default


def settings_set(key: str, value: str):
    try:
        con = sqlite3.connect(DB_FILE)
        cur = con.cursor()
        cur.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)", (key, value))
        con.commit(); con.close()
    except Exception:
        pass


# --- Automatic mode persistence helpers ---
def auto_get_config() -> dict:
    """Return {'out': str|None, 'sources': [str, ...]} from DB."""
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    out_dir = None
    try:
        cur.execute("SELECT out_dir FROM auto_config WHERE id=1")
        r = cur.fetchone()
        if r:
            out_dir = r[0]
    except Exception:
        out_dir = None
    sources: list[str] = []
    try:
        cur.execute("SELECT path FROM auto_sources WHERE IFNULL(active,1)=1 ORDER BY id")
        sources = [row[0] for row in cur.fetchall() if row and row[0]]
    except Exception:
        sources = []
    con.close()
    return {"out": out_dir, "sources": sources}


def auto_set_config(out_dir: str | None, sources: list[str]):
    """Persist out_dir and mark provided sources as active (others inactive). Keep last_seen values."""
    con = sqlite3.connect(DB_FILE)
    cur = con.cursor()
    try:
        # Upsert config row id=1
        cur.execute("INSERT INTO auto_config(id, out_dir, created_at) VALUES(1, ?, ?) ON CONFLICT(id) DO UPDATE SET out_dir=excluded.out_dir", (out_dir, datetime.now().isoformat(timespec="seconds")))
    except Exception:
        try:
            # Fallback for SQLite versions without upsert
            cur.execute("DELETE FROM auto_config WHERE id=1")
            cur.execute("INSERT INTO auto_config(id, out_dir, created_at) VALUES(1, ?, ?)", (out_dir, datetime.now().isoformat(timespec="seconds")))
        except Exception:
            pass
    # Normalize paths and set active flags
    want = set([str(p) for p in (sources or []) if p])
    try:
        # Ensure rows exist for wanted sources (preserve last_seen if already there)
        for p in want:
            try:
                cur.execute("INSERT OR IGNORE INTO auto_sources(path, last_seen, active) VALUES(?, NULL, 1)", (p,))
                cur.execute("UPDATE auto_sources SET active=1 WHERE path=?", (p,))
            except Exception:
                pass
        # Mark non-included as inactive
        if want:
            placeholders = ",".join(["?"] * len(want))
            cur.execute("UPDATE auto_sources SET active=0 WHERE path NOT IN ({})".format(placeholders), tuple(want))
        else:
            cur.execute("UPDATE auto_sources SET active=0")
    except Exception:
        pass
    con.commit()
    con.close()


def auto_get_last_seen(path: str) -> float | None:
    try:
        con = sqlite3.connect(DB_FILE)
        cur = con.cursor()
        cur.execute("SELECT last_seen FROM auto_sources WHERE path=?", (path,))
        r = cur.fetchone()
        con.close()
        if r and r[0] is not None:
            return float(r[0])
    except Exception:
        return None
    return None


def auto_update_last_seen(path: str, ts: float):
    try:
        con = sqlite3.connect(DB_FILE)
        cur = con.cursor()
        cur.execute("INSERT OR IGNORE INTO auto_sources(path, last_seen, active) VALUES(?, ?, 1)", (path, ts))
        cur.execute("UPDATE auto_sources SET last_seen=?, active=1 WHERE path=?", (ts, path))
        con.commit()
        con.close()
    except Exception:
        pass

def auto_set_running(is_on: bool):
    try:
        con = sqlite3.connect(DB_FILE)
        cur = con.cursor()
        cur.execute("INSERT OR REPLACE INTO auto_control(k, v) VALUES('running', ?)", ("1" if is_on else "0",))
        con.commit(); con.close()
    except Exception:
        pass

def auto_is_running() -> bool:
    try:
        con = sqlite3.connect(DB_FILE)
        cur = con.cursor()
        cur.execute("SELECT v FROM auto_control WHERE k='running'")
        r = cur.fetchone()
        con.close()
        return bool(r and str(r[0]) == '1')
    except Exception:
        return False


"""Background headless worker removed per requirements."""


def db_get_history_detailed():
    """Return sessions with nested files info for web UI."""
    sessions, files_by_session = db_get_history()
    out = []
    for (
        sid, started_at, src, success_dir, df, dt, file_cnt, rows, s, f, w
    ) in sessions:
        files = []
        max_fid = None
        for (
            fid, path, mtime, ext, rows_total, s2, f2, w2, overall
        ) in files_by_session.get(sid, []):
            if max_fid is None or (isinstance(fid, int) and fid > max_fid):
                max_fid = fid
            files.append({
                "id": fid,
                "name": Path(path).name,
                "path": path,
                "mtime": (mtime or "").replace("T", " "),
                "ext": ext,
                "rows": int(rows_total or 0),
                "S": int(s2 or 0),
                "F": int(f2 or 0),
                "W": int(w2 or 0),
                "overall": overall,
            })
        # Build procession code and compact fields for UI
        dt_obj = datetime.fromisoformat(started_at)
        code = f"P_{dt_obj.strftime('%d%m%y_%H%M%S')}_{int(file_cnt or 0)}"
        # derive mode from success dir name
        mode = "AUTOMATIC" if (success_dir or "").upper().find("AUTOMATIC") >= 0 else "MANUAL"
        # mark latest file(s)
        for fobj in files:
            fobj["latest"] = (fobj["id"] == max_fid)
        out.append({
            "session_id": sid,
            "name": code,
            "date": dt_obj.strftime("%Y-%m-%d %H:%M:%S"),
            "mode": mode,
            "files": int(file_cnt or 0),
            "rows": int(rows or 0),
            "S": int(s or 0),
            "F": int(f or 0),
            "W": int(w or 0),
            "children": files,
        })
    return out


def db_get_processed_count(original_path: str) -> int:
    """Return how many times this original file path appears in files table."""
    try:
        con = sqlite3.connect(DB_FILE)
        cur = con.cursor()
        cur.execute("SELECT COUNT(1) FROM files WHERE original_path=?", (original_path,))
        row = cur.fetchone()
        con.close()
        return int(row[0]) if row and row[0] is not None else 0
    except Exception:
        return 0


def db_was_processed(original_path: str, mtime: float) -> bool:
    """Return True if a file at this path with this exact modified_time (to seconds) was already recorded."""
    try:
        iso = datetime.fromtimestamp(mtime).isoformat(timespec="seconds")
        con = sqlite3.connect(DB_FILE)
        cur = con.cursor()
        cur.execute(
            "SELECT 1 FROM files WHERE original_path=? AND modified_time=? LIMIT 1",
            (original_path, iso),
        )
        row = cur.fetchone()
        con.close()
        return bool(row)
    except Exception:
        return False


# --- Utils ---
def parse_ddmmyy(s: str) -> datetime | None:
    s = (s or "").strip()
    if not s:
        return None
    try:
        # DD-MM-YY
        return datetime.strptime(s, "%d-%m-%y")
    except Exception:
        return None


def fmt_ddmmyy_hhmmss(dt: datetime) -> str:
    return dt.strftime("%d%m%y_%H%M%S")

def guess_script_name_from_filename(path: str) -> str:
    """Best-effort script name extraction from filename; fallback to 'success'."""
    base = Path(path).stem
    # Prefer a token following 'script' or at start; letters/digits/underscore/dash
    m = re.search(r"script[_-]*([A-Za-z0-9_-]{2,})", base, re.I)
    if m:
        return m.group(1).lower()
    m2 = re.search(r"([A-Za-z][A-Za-z0-9_-]{2,})", base)
    if m2:
        return m2.group(1).lower()
    return "success"


def ensure_success_base(base_path: str) -> str:
    """Ensure a base folder exists; if not ending with SUCCESS, append it."""
    p = Path(base_path)
    if p.name.lower() != "success":
        p = p / "SUCCESS"
    p.mkdir(parents=True, exist_ok=True)
    return str(p)


def create_success_run_dir(base_path: str, mode: str) -> str:
    """Create a per-run SUCCESS subfolder named 'SUCCESS - MODE - DDMMYY - HHMMSS'."""
    mode_part = "AUTOMATIC" if str(mode).upper().startswith("AUTO") else "MANUAL"
    now = datetime.now()
    sub = f"SUCCESS - {mode_part} - {now.strftime('%d%m%y')} - {now.strftime('%H%M%S')}"
    p = Path(ensure_success_base(base_path)) / sub
    p.mkdir(parents=True, exist_ok=True)
    return str(p)


def compute_date_range_for_dir(src: str) -> tuple[str | None, str | None]:
    """Return (from_ddmmyy, to_ddmmyy) based on modified dates of allowed files in src."""
    if not src or not os.path.isdir(src):
        return None, None
    mtimes = []
    try:
        # recursive (covers nested folders)
        for root, _dirs, names in os.walk(src):
            for name in names:
                if Path(name).suffix.lower() not in ALLOWED_EXTS:
                    continue
                try:
                    mtimes.append(os.path.getmtime(os.path.join(root, name)))
                except Exception:
                    pass
    except Exception:
        pass
    if not mtimes:
        return None, None
    mn = datetime.fromtimestamp(min(mtimes))
    mx = datetime.fromtimestamp(max(mtimes))
    return mn.strftime("%d-%m-%y"), mx.strftime("%d-%m-%y")


# --- UI ---
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        self.geometry("1360x900")
        self.configure(bg="#121212")
        self.minsize(1200, 720)

        # Fonts and theme
        self.option_add("*Font", ("SF Pro Display", 12))
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        colors = {
            "bg": "#121212",
            "fg": "#E0E0E0",
            "muted": "#A0A0A0",
            "card": "#1E1E1E",
            "accent": "#2D7DFF",
            "success": "#2ecc71",
            "fail": "#e74c3c",
            "warn": "#f1c40f",
        }
        style.configure("TLabel", background=colors["bg"], foreground=colors["fg"]) 
        style.configure("Card.TFrame", background=colors["card"], relief="flat")
        style.configure("TFrame", background=colors["bg"]) 
        style.configure(
            "TButton",
            background=colors["card"],
            foreground=colors["fg"],
            borderwidth=0,
            padding=8,
        )
        style.map("TButton", background=[("active", "#2A2A2A")])
        style.configure(
            "TEntry",
            fieldbackground=colors["card"],
            background=colors["card"],
            foreground=colors["fg"],
        )
        style.configure(
            "Treeview",
            background=colors["card"],
            fieldbackground=colors["card"],
            foreground=colors["fg"],
            borderwidth=0,
        )
        style.configure("Treeview.Heading", background=colors["card"], foreground=colors["muted"])

        # Title
        ttk.Label(self, text=APP_NAME, font=("SF Pro Display", 22, "bold")).pack(pady=(16, 0))
        tk.Frame(self, height=38, bg=colors["bg"]).pack()  # spacer

        # Layout
        container = ttk.Frame(self)
        container.pack(fill=tk.BOTH, expand=True, padx=16, pady=8)
        self.panes = ttk.Panedwindow(container, orient=tk.HORIZONTAL)
        self.panes.pack(fill=tk.BOTH, expand=True)

        # Left pane (history)
        self.left = ttk.Frame(self.panes, width=440)
        self.panes.add(self.left, weight=1)
        ttk.Label(self.left, text="Summary & History", font=("SF Pro Display", 12, "bold")).pack(
            anchor="w", pady=(0, 8)
        )
        cols = ("when", "src", "files", "rows", "S", "F", "W")
        self.tree = ttk.Treeview(self.left, columns=cols, show="tree headings", selectmode="browse")
        for i, h in enumerate(["Session", "Source", "Files", "Rows", "S", "F", "W"]):
            self.tree.heading(cols[i] if i > 0 else "when", text=h)
        self.tree.column("when", width=160)
        self.tree.column("src", width=140)
        self.tree.column("files", width=60, anchor="center")
        self.tree.column("rows", width=60, anchor="center")
        self.tree.column("S", width=40, anchor="center")
        self.tree.column("F", width=40, anchor="center")
        self.tree.column("W", width=40, anchor="center")
        self.tree.tag_configure("SUCCESS", foreground=colors["success"]) 
        self.tree.tag_configure("FAILED", foreground=colors["fail"]) 
        self.tree.tag_configure("WARN", foreground=colors["warn"]) 
        self.tree.pack(fill=tk.BOTH, expand=True)

        # Right pane (controls)
        self.right = ttk.Frame(self.panes)
        self.panes.add(self.right, weight=3)
        card = ttk.Frame(self.right, style="Card.TFrame")
        card.pack(fill=tk.X, padx=8, pady=8)

        r = 0
        ttk.Label(card, text="Source").grid(row=r, column=0, sticky="w", padx=12, pady=(12, 4))
        self.src_var = tk.StringVar()
        e1 = ttk.Entry(card, textvariable=self.src_var, width=70)
        e1.grid(row=r + 1, column=0, sticky="we", padx=12)
        ttk.Button(card, text="Browse…", command=self.browse_src).grid(row=r + 1, column=1, sticky="e", padx=12)

        ttk.Label(card, text="Date DD-MM-YY (modified)").grid(row=r + 2, column=0, sticky="w", padx=12, pady=(12, 4))
        dates = ttk.Frame(card, style="Card.TFrame")
        dates.grid(row=r + 3, column=0, columnspan=2, sticky="we", padx=12)
        self.from_var = tk.StringVar()
        self.to_var = tk.StringVar()
        ttk.Entry(dates, textvariable=self.from_var, width=16).pack(side=tk.LEFT, padx=(0, 12))
        ttk.Label(dates, text="to").pack(side=tk.LEFT)
        ttk.Entry(dates, textvariable=self.to_var, width=16).pack(side=tk.LEFT, padx=(12, 0))

        ttk.Label(card, text="SUCCESS folder").grid(row=r + 4, column=0, sticky="w", padx=12, pady=(12, 4))
        self.out_var = tk.StringVar()
        ttk.Entry(card, textvariable=self.out_var, width=70).grid(row=r + 5, column=0, sticky="we", padx=12)
        ttk.Button(card, text="Browse…", command=self.browse_out).grid(row=r + 5, column=1, sticky="e", padx=12)

        actions = ttk.Frame(card, style="Card.TFrame")
        actions.grid(row=r + 6, column=0, columnspan=2, sticky="we", padx=12, pady=12)
        self.bg_running = False
        ttk.Button(actions, text="Process Now", command=self.process_now).pack(side=tk.LEFT)
        ttk.Button(actions, text="Start Background", command=self.start_background).pack(side=tk.LEFT, padx=8)
        ttk.Button(actions, text="Stop", command=self.stop_background).pack(side=tk.LEFT)
        ttk.Button(actions, text="Open DB", command=self.open_db_window).pack(side=tk.RIGHT)
        ttk.Button(actions, text="Clear DB", command=self.clear_db).pack(side=tk.RIGHT, padx=(8, 0))

        card.columnconfigure(0, weight=1)
        self.status_var = tk.StringVar(value="Idle")
        ttk.Label(self.right, textvariable=self.status_var).pack(anchor="w", padx=8, pady=(0, 8))

        db_init()
        self.refresh_history()

    def browse_src(self):
        d = filedialog.askdirectory(title="Select folder to process")
        if d:
            self.src_var.set(d)
            # Auto-fill date range from folder
            f, t = compute_date_range_for_dir(d)
            if f:
                self.from_var.set(f)
            if t:
                self.to_var.set(t)
            log(f"Source selected: {d} | auto date from={f} to={t}")

    def browse_out(self):
        d = filedialog.askdirectory(title="Select base folder for SUCCESS")
        if d:
            self.out_var.set(ensure_success_base(d))
            log(f"Output selected: {self.out_var.get()}")

    def parse_date_range(self):
        df = parse_ddmmyy(self.from_var.get())
        dt = parse_ddmmyy(self.to_var.get())
        if df and dt and dt < df:
            df, dt = dt, df
        if df: df = datetime(df.year, df.month, df.day, 0, 0, 0)
        if dt: dt = datetime(dt.year, dt.month, dt.day, 23, 59, 59)
        return df, dt

    def list_target_files(self, src: str, df: datetime | None, dt: datetime | None):
        # Normalize upper bound to end-of-day if time is 00:00:00 (common when typing dates)
        if dt and (dt.hour, dt.minute, dt.second) == (0, 0, 0):
            dt = datetime(dt.year, dt.month, dt.day, 23, 59, 59)
        log(f"Scan directory: {src} with date filter from={df} to={dt}")
        files: list[tuple[str,float,str]] = []
        if not src or not os.path.isdir(src):
            log("Source path invalid or not a directory")
            return files
        for root, _dirs, names in os.walk(src):
            for name in names:
                ext = Path(name).suffix.lower()
                if ext not in ALLOWED_EXTS:
                    continue
                path = os.path.join(root, name)
                try:
                    mtime = os.path.getmtime(path)
                except Exception as e:
                    log(f"Skip unreadable file: {path} err={e}")
                    continue
                if df and mtime < df.timestamp():
                    continue
                if dt and mtime > dt.timestamp():
                    continue
                files.append((path, mtime, ext))
        files.sort(key=lambda t: t[1])
        # Filter out .csv duplicates when a .txt with the same timestamped stem exists.
        # Pattern: log_<scriptname>_MMDDYY_HHMMSS[-N]? (strict)
        stem_rx = re.compile(r"^log_[A-Za-z0-9_-]+_\d{6}_\d{6}(?:-\d+)?$", re.I)
        stems: dict[str, set[str]] = {}
        for path, _m, ext in files:
            p = Path(path)
            st = p.stem
            if stem_rx.match(st):
                stems.setdefault(st.lower(), set()).add(ext)
        if stems:
            filtered = []
            for tup in files:
                p = Path(tup[0]); st = p.stem
                if stem_rx.match(st) and ".txt" in stems.get(st.lower(), set()) and tup[2] == ".csv":
                    # skip csv twin when txt exists
                    continue
                filtered.append(tup)
            files = filtered
        log(f"Found {len(files)} files to process")
        return files

    def process_file(
        self,
        session_id: int,
        out_success_dir: str,
        path: str,
        mtime: float,
        ext: str,
        ctx: dict | None = None,
    ):
        log(f"Analyze file: {path}")
        t0 = time.perf_counter()
        stats = analyze_file(path)
        db_add_file(session_id, path, mtime, ext, stats)
        # Successful files must have all rows SUCCESS (no warnings or failures)
        if (
            stats.get("total", 0) > 0
            and stats.get("failed", 0) == 0
            and stats.get("skipped", 0) == 0
        ):
            ts = fmt_ddmmyy_hhmmss(datetime.now())
            script_part = guess_script_name_from_filename(path)
            stem = f"log_{script_part}_{ts}"
            dest = Path(out_success_dir) / f"{stem}{ext}"
            # Ensure uniqueness if multiple successes happen within
            # the same second
            counter = 1
            while dest.exists():
                dest = Path(out_success_dir) / f"{stem}-{counter}{ext}"
                counter += 1
            try:
                # Read original content as text
                f, enc = try_open(path)
                with f:
                    if enc == "binary":
                        content = f.read()
                        original_text = content.decode("utf-8", errors="ignore")
                    else:
                        original_text = f.read()
                duration = time.perf_counter() - t0

                # Build header as plain structured text (no table)
                now_iso = datetime.now().isoformat(timespec="seconds")
                mode = (ctx or {}).get("mode", "MANUAL")
                sess_started = (ctx or {}).get("session_started_at")
                src_dir = (ctx or {}).get("source_dir")
                run_dir = out_success_dir
                processed_n = db_get_processed_count(path)
                fmt_mtime_dt = datetime.fromtimestamp(mtime)
                fmt_mtime = fmt_mtime_dt.isoformat(
                    timespec='seconds'
                )
                header_text = (
                    "==== LOGS TRACKER & ANALYZER – SUCCESS COPY ====\n\n"
                    f"Processed times: {processed_n}\n"
                    f"Procession started: {sess_started or now_iso}\n"
                    f"Procession mode: {mode}\n"
                    f"Source: {src_dir}\n"
                    f"SUCCESS run dir: {run_dir}\n"
                    f"Original file: {path}\n"
                    f"Original modified: {fmt_mtime}\n"
                    f"Extension: {ext}\n"
                    f"Processed count: {processed_n}\n"
                    f"Total (physical lines): {stats.get('total', 0)}\n"
                    f"Success (rows): {stats.get('success', 0)}\n"
                    f"Failed (rows): {stats.get('failed', 0)}\n"
                    f"Warning/Skipped (rows): {stats.get('skipped', 0)}\n"
                    f"Time consumed (seconds): {duration:.3f}\n\n"
                    "==== BEGIN ORIGINAL CONTENT ====\n\n"
                )

                with open(dest, "w", encoding="utf-8", newline="\n") as wf:
                    wf.write(header_text)
                    wf.write(original_text)
                log(f"Wrote SUCCESS file with header to: {dest}")
            except Exception:
                # fallback: write binary copy
                with open(path, "rb") as rf, open(dest, "wb") as wf:
                    wf.write(rf.read())
                log(f"Wrote SUCCESS file (fallback) to: {dest}")
        return stats

    def _run_process(self, mode: str = "MANUAL"):
        src = self.src_var.get().strip()
        out = self.out_var.get().strip()
        if not src:
            messagebox.showwarning(APP_NAME, "Please select 'Path to be processed'.")
            return
        if not out:
            messagebox.showwarning(APP_NAME, "Please choose 'SUCCESS output folder'.")
            return
        out = create_success_run_dir(out, mode)
        df, dt = self.parse_date_range()

        log("Start processing run")
        sid = db_start_session(src, out, df.isoformat() if df else None, dt.isoformat() if dt else None)
        sess_started_at = datetime.now().isoformat(timespec="seconds")
        files = self.list_target_files(src, df, dt)
        processed = 0
        rows_total = succ = fail = warn = 0
        ctx = {"mode": mode, "session_started_at": sess_started_at, "source_dir": src}
        for (path, mtime, ext) in files:
            st = self.process_file(sid, out, path, mtime, ext, ctx)
            processed += 1
            rows_total += st.get("total", 0)
            succ += st.get("success", 0)
            fail += st.get("failed", 0)
            warn += st.get("skipped", 0)
            self.status_var.set(f"Processed {processed}/{len(files)}…")
            self.update_idletasks()
        msg = f"Done. Files: {processed} | Rows: {rows_total} | S:{succ} F:{fail} W:{warn}"
        log(msg)
        self.status_var.set(msg)
        self.refresh_history()

    def process_now(self):
        self._run_process("MANUAL")

    def start_background(self):
        if self.bg_running:
            return
        self.bg_running = True
        self.status_var.set("Background processing started…")
        log("Background processing started")

        def loop():
            try:
                while self.bg_running:
                    self._run_process("AUTOMATIC")
                    # sleep ~30s in small steps to allow responsive stop
                    for _ in range(30):
                        if not self.bg_running:
                            break
                        time.sleep(1)
            finally:
                self.status_var.set("Background stopped.")
                log("Background processing stopped")

        threading.Thread(target=loop, daemon=True).start()

    def stop_background(self):
        self.bg_running = False

    def refresh_history(self):
        log("Refresh history in UI")
        for i in self.tree.get_children():
            self.tree.delete(i)
        sessions, files_by_session = db_get_history()
        for (sid, started_at, src, success_dir, df, dt, file_cnt, rows, s, f, w) in sessions:
            when = started_at.replace("T", " ")
            node = self.tree.insert(
                "", "end", iid=f"s{sid}", text=f"Session #{sid}",
                values=(when, os.path.basename(src or ""), file_cnt, rows, s, f, w)
            )
            # children files
            for (fid, path, mtime, ext, overall) in files_by_session.get(sid, []):
                tag = (
                    "SUCCESS" if overall == "SUCCESS" else
                    ("WARN" if overall.startswith("SKIPPED") else ("FAILED" if overall == "FAILED" else ""))
                )
                self.tree.insert(
                    node, "end", iid=f"f{sid}_{fid}", text=Path(path).name,
                    values=(mtime.replace("T", " "), ext), tags=(tag,)
                )

    def open_db_window(self):
        top = tk.Toplevel(self)
        top.title("Processed Files (grouped by session)")
        top.geometry("800x500")
        style = ttk.Style(top)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TFrame", background="#121212")
        style.configure("Treeview", background="#1E1E1E", fieldbackground="#1E1E1E", foreground="#E0E0E0")
        frame = ttk.Frame(top)
        frame.pack(fill=tk.BOTH, expand=True)
        tree = ttk.Treeview(frame, columns=("mtime", "ext", "rows", "S", "F", "W"), show="tree headings")
        for i, h in enumerate(["File", "Modified", "Ext", "Rows", "S", "F", "W"]):
            tree.heading(["", "mtime", "ext", "rows", "S", "F", "W"][i], text=h)
        tree.column("mtime", width=160)
        tree.column("ext", width=60, anchor="center")
        tree.column("rows", width=60, anchor="center")
        tree.column("S", width=40, anchor="center")
        tree.column("F", width=40, anchor="center")
        tree.column("W", width=40, anchor="center")
        tree.pack(fill=tk.BOTH, expand=True)
        sessions, files_by_session = db_get_history()
        for (sid, started_at, src, success_dir, df, dt, *_rest) in sessions:
            node = tree.insert("", "end", text=f"Session #{sid} – {started_at.replace('T',' ')}")
            for (fid, path, mtime, ext, overall) in files_by_session.get(sid, []):
                tree.insert(node, "end", text=str(path), values=(mtime.replace("T"," "), ext))

    # Minimalist: short labels and Clear DB action
    def clear_db(self):
        if not messagebox.askyesno(APP_NAME, "Clear all history? This cannot be undone."):
            return
        db_clear()
        self.refresh_history()
        self.status_var.set("DB cleared.")


def main(argv=None):
    argv = argv or sys.argv[1:]
    # GUI only; use --tk to force Tkinter fallback
    # Headless/background mode removed
    # Ensure any legacy headless.log file is cleaned up
    try:
        p = Path(__file__).with_name("headless.log")
        if p.exists():
            p.unlink(missing_ok=True) if hasattr(p, 'unlink') else os.remove(str(p))
    except Exception:
        pass

    # Prefer HTML/CSS minimalist UI if pywebview is available (native WebView) unless --tk is forced
    if WEBVIEW_AVAILABLE and "--tk" not in argv:
        db_init()

        class WebAPI:
            def __init__(self):
                self.bg_running = False
                self.bg_thread = None
                self.auto_running = False
                self.auto_thread = None
                self._observers = []  # watchdog observers if used
                self._tick = 0  # increment when procession occurs
                self._tray_enabled = False
                self._db_cleared = False

            # Folder pickers
            def pick_source_dir(self):
                root = tk.Tk(); root.withdraw()
                try:
                    d = filedialog.askdirectory(title="Select folder to process")
                finally:
                    root.destroy()
                return d or ""

            def pick_success_dir(self):
                root = tk.Tk(); root.withdraw()
                try:
                    d = filedialog.askdirectory(title="Select base folder for SUCCESS")
                finally:
                    root.destroy()
                return ensure_success_base(d) if d else ""

            # Dates
            def get_date_range(self, src_dir: str):
                f, t = compute_date_range_for_dir(src_dir)
                return {"from": f or "", "to": t or ""}

            # Processing
            def process_now(self, src_dir: str, success_dir: str, from_ddmmyy: str, to_ddmmyy: str):
                if not src_dir:
                    return {"error": "Select source folder"}
                if not success_dir:
                    return {"error": "Select SUCCESS folder"}
                success_dir = create_success_run_dir(success_dir, "MANUAL")
                df = parse_ddmmyy(from_ddmmyy) if from_ddmmyy else None
                dt = parse_ddmmyy(to_ddmmyy) if to_ddmmyy else None
                if df and dt and dt < df:
                    df, dt = dt, df
                # Normalize upper bound to end of day
                if dt and (dt.hour, dt.minute, dt.second) == (0, 0, 0):
                    dt = datetime(dt.year, dt.month, dt.day, 23, 59, 59)
                sid = db_start_session(src_dir, success_dir, df.isoformat() if df else None, dt.isoformat() if dt else None)
                sess_started_at = datetime.now().isoformat(timespec="seconds")
                rows_total = succ = fail = warn = files = 0
                ctx = {"mode": "MANUAL", "session_started_at": sess_started_at, "source_dir": src_dir}
                for path, mtime, ext in App.list_target_files(App, src_dir, df, dt):
                    st = App.process_file(App, sid, success_dir, path, mtime, ext, ctx)
                    files += 1
                    rows_total += st.get("total", 0)
                    succ += st.get("success", 0)
                    fail += st.get("failed", 0)
                    warn += st.get("skipped", 0)
                if files > 0:
                    self._tick += 1
                return {"files": files, "rows": rows_total, "S": succ, "F": fail, "W": warn}

            def clear_db(self):
                db_clear()
                # Mark cleared to avoid auto-recreating schema on read-only calls
                self._db_cleared = True
                try:
                    self._tick += 1
                except Exception:
                    pass
                return {"ok": True}

            def start_background(self, src_dir: str, success_dir: str, from_ddmmyy: str, to_ddmmyy: str):
                if self.bg_running:
                    return {"ok": True}
                if not src_dir:
                    return {"error": "Select source folder"}
                if not success_dir:
                    return {"error": "Select SUCCESS folder"}
                base_success = ensure_success_base(success_dir)
                df = parse_ddmmyy(from_ddmmyy) if from_ddmmyy else None
                dt = parse_ddmmyy(to_ddmmyy) if to_ddmmyy else None
                if df and dt and dt < df:
                    df, dt = dt, df
                if dt and (dt.hour, dt.minute, dt.second) == (0, 0, 0):
                    dt = datetime(dt.year, dt.month, dt.day, 23, 59, 59)

                def loop():
                    try:
                        while self.bg_running:
                            run_dir = create_success_run_dir(base_success, "AUTOMATIC")
                            sid = db_start_session(
                                src_dir, run_dir,
                                df.isoformat() if df else None,
                                dt.isoformat() if dt else None,
                            )
                            sess_started_at = datetime.now().isoformat(timespec="seconds")
                            ctx = {"mode": "AUTOMATIC", "session_started_at": sess_started_at, "source_dir": src_dir}
                            for path, mtime, ext in App.list_target_files(App, src_dir, df, dt):
                                App.process_file(App, sid, run_dir, path, mtime, ext, ctx)
                            for _ in range(30):
                                if not self.bg_running:
                                    break
                                time.sleep(1)
                    finally:
                        self.bg_running = False

                self.bg_running = True
                self.bg_thread = threading.Thread(target=loop, daemon=True)
                self.bg_thread.start()
                return {"ok": True}

            def stop_background(self):
                self.bg_running = False
                # thread ends on its own; avoid blocking join to keep UI responsive
                return {"ok": True}

            # Automatic mode (multi-folder): start/stop with simple polling
            def auto_start(self, payload: dict):
                if self.auto_running:
                    return {"ok": True}
                try:
                    sources = list(payload.get("sources") or [])
                    out = str(payload.get("out") or "")
                except Exception:
                    return {"error": "Invalid payload"}
                if not sources:
                    return {"error": "No sources"}
                if not out:
                    return {"error": "Pick SUCCESS folder"}
                # Persist config
                try:
                    auto_set_config(out, sources)
                except Exception:
                    pass
                base_success = ensure_success_base(out)

                # Try zero-lag file watching with watchdog; fallback to polling
                try:
                    from watchdog.observers import Observer  # type: ignore
                    from watchdog.events import FileSystemEventHandler  # type: ignore
                    watchdog_ok = True
                except Exception:
                    watchdog_ok = False

                def loop():
                    try:
                        while self.auto_running:
                            # For each source, scan and process new files since last run
                            for src in sources:
                                try:
                                    last_seen = auto_get_last_seen(src) or 0.0
                                    # Include files with mtime >= last_seen; we'll de-dup per file using DB
                                    df_dt = datetime.fromtimestamp(last_seen) if last_seen else None
                                    candidates = list(App.list_target_files(App, src, df_dt, None))
                                    # Filter out already recorded files (same path and same second mtime)
                                    files_to_process = [(p, m, e) for (p, m, e) in candidates if not db_was_processed(p, m)]
                                    if not files_to_process:
                                        continue
                                    run_dir = create_success_run_dir(base_success, "AUTOMATIC")
                                    sid = db_start_session(src, run_dir, None, None)
                                    sess_started_at = datetime.now().isoformat(timespec="seconds")
                                    ctx_base = {"mode": "AUTOMATIC", "source_dir": src, "session_started_at": sess_started_at}
                                    max_m = last_seen
                                    for path, mtime, ext in files_to_process:
                                        App.process_file(App, sid, run_dir, path, mtime, ext, ctx_base)
                                        try:
                                            if mtime and mtime > max_m:
                                                max_m = mtime
                                        except Exception:
                                            pass
                                    if max_m and max_m > last_seen:
                                        auto_update_last_seen(src, max_m)
                                        self._tick += 1
                                except Exception as e:
                                    log(f"auto: error processing src={src} err={e}")
                            # Sleep a short interval for responsiveness under high frequency
                            for _ in range(1):
                                if not self.auto_running:
                                    break
                                time.sleep(1)
                    finally:
                        self.auto_running = False

                self.auto_running = True
                if watchdog_ok:
                    # Start watchdog observers per source
                    class Handler(FileSystemEventHandler):
                        def __init__(self, src_root: str):
                            super().__init__()
                            self.src_root = src_root
                        def on_created(self, event):
                            try:
                                if getattr(event, 'is_directory', False):
                                    return
                                p = event.src_path
                                ext = Path(p).suffix.lower()
                                if ext not in ALLOWED_EXTS:
                                    return
                                # wait a moment to allow write to finish
                                time.sleep(0.2)
                                try:
                                    mtime = os.path.getmtime(p)
                                except Exception:
                                    return
                                if db_was_processed(p, mtime):
                                    return
                                run_dir = create_success_run_dir(base_success, "AUTOMATIC")
                                sid = db_start_session(self.src_root, run_dir, None, None)
                                ctx = {"mode": "AUTOMATIC", "source_dir": self.src_root, "session_started_at": datetime.now().isoformat(timespec="seconds")}
                                App.process_file(App, sid, run_dir, p, mtime, ext, ctx)
                                auto_update_last_seen(self.src_root, mtime)
                                self_api._tick += 1
                            except Exception as e:
                                log(f"watchdog: error {e}")
                        def on_modified(self, event):
                            # treat fast saves as created if missed
                            self.on_created(event)

                    try:
                        # give handler access to api tick
                        self_api = self
                        for src in sources:
                            h = Handler(src)
                            ob = Observer()
                            ob.schedule(h, src, recursive=True)
                            ob.daemon = True
                            ob.start()
                            self._observers.append(ob)
                    except Exception as e:
                        log(f"watchdog setup failed, falling back to polling: {e}")
                        # Fallback to polling if observers fail
                        self._observers.clear()
                        self.auto_thread = threading.Thread(target=loop, daemon=True)
                        self.auto_thread.start()
                    try:
                        auto_set_running(True)
                    except Exception:
                        pass
                    return {"ok": True, "mode": "watchdog"}
                else:
                    # Polling fallback
                    self.auto_thread = threading.Thread(target=loop, daemon=True)
                    self.auto_thread.start()
                    try:
                        auto_set_running(True)
                    except Exception:
                        pass
                    return {"ok": True, "mode": "polling"}

            def auto_stop(self):
                self.auto_running = False
                # stop observers
                try:
                    for ob in self._observers:
                        try:
                            ob.stop(); ob.join(timeout=1.0)
                        except Exception:
                            pass
                finally:
                    self._observers.clear()
                try:
                    auto_set_running(False)
                except Exception:
                    pass
                return {"ok": True}

            # Called by the UI when the user confirms closing while Auto is ON.
            # Ensures Auto is stopped and observers are cleaned up; JS will then
            # request the window to close.
            def confirm_close_now(self):
                try:
                    self.auto_stop()
                except Exception:
                    pass
                return {"ok": True}

            def get_tick(self):
                try:
                    return {"tick": int(self._tick)}
                except Exception:
                    return {"tick": 0}

            def auto_get_config(self):
                try:
                    return auto_get_config()
                except Exception:
                    return {"out": None, "sources": []}

            def auto_set_config(self, out_dir: str | None, sources: list[str]):
                try:
                    auto_set_config(out_dir, sources or [])
                    return {"ok": True}
                except Exception:
                    return {"error": "Failed to save"}

            def get_history(self):
                # If DB was cleared and placeholder exists, return empty without touching SQLite
                try:
                    if getattr(self, '_db_cleared', False) and (os.path.exists(DB_FILE) and os.path.getsize(DB_FILE) == 0):
                        return []
                except Exception:
                    pass
                sessions, files = db_get_history()
                # Normalize into simple JSON-serializable structures
                out = []
                for (sid, started_at, src, success_dir, df, dt, file_cnt, rows, s, f, w) in sessions:
                    out.append({
                        "session_id": sid,
                        "started_at": started_at.replace("T", " "),
                        "source": src,
                        "success_dir": success_dir,
                        "files": int(file_cnt or 0),
                        "rows": int(rows or 0),
                        "S": int(s or 0), "F": int(f or 0), "W": int(w or 0),
                    })
                return out

            def get_history_detailed(self):
                try:
                    if getattr(self, '_db_cleared', False) and (os.path.exists(DB_FILE) and os.path.getsize(DB_FILE) == 0):
                        return []
                except Exception:
                    pass
                return db_get_history_detailed()

            def preview_file(self, file_id: int, max_lines: int = 300):
                # Look up path and ext
                con = sqlite3.connect(DB_FILE)
                cur = con.cursor()
                cur.execute(
                    "SELECT original_path, ext, rows_total, success_count, failed_count, skipped_count FROM files WHERE id=?",
                    (file_id,),
                )
                row = cur.fetchone()
                con.close()
                if not row:
                    return {"error": "File not found in DB"}
                path, ext, rows_total, s_cnt, f_cnt, w_cnt = row
                if not path or not os.path.exists(path):
                    return {"error": "File not found on disk"}
                lines = []
                try:
                    if ext.lower() == ".txt":
                        f, _enc = try_open(path)
                        with f:
                            count = 0
                            for idx, raw in enumerate(f, start=1):
                                try:
                                    text = raw if isinstance(raw, str) else raw.decode("utf-8", errors="ignore")
                                except Exception:
                                    text = str(raw)
                                text = text.rstrip("\n\r")
                                if not text:
                                    continue
                                # Prefer count-summary classification first (non-zero only), else regular token-based
                                kind = classify_count_line(text) or classify_text_line(text) or "INFO"
                                lines.append({"ln": idx, "text": text, "kind": kind})
                                count += 1
                                if max_lines and max_lines > 0 and count >= max_lines:
                                    break
                    elif ext.lower() == ".csv":
                        f, enc = try_open(path)
                        with f:
                            if enc == "binary":
                                content = f.read()
                                text = content.decode("utf-8", errors="ignore")
                            else:
                                text = f.read()
                        sniffer = csv.Sniffer()
                        try:
                            lines_split = text.splitlines()
                            first = lines_split[0] if len(lines_split) > 0 else ","
                            second = lines_split[1] if len(lines_split) > 1 else ","
                            probe = first + "\n" + second
                            dialect = sniffer.sniff(probe)
                        except Exception:
                            dialect = csv.excel
                        reader = csv.reader(text.splitlines(), dialect)
                        header = None
                        count = 0
                        for i, rowv in enumerate(reader, start=1):
                            if i == 0:
                                header = rowv
                                lines.append({"ln": i, "text": ", ".join(header), "kind": "INFO"})
                                continue
                            kind = classify_csv_row(header or [], rowv) or "INFO"
                            sample = ", ".join(rowv)
                            if len(sample) > 200:
                                sample = sample[:200] + "…"
                            lines.append({"ln": i, "text": sample, "kind": kind})
                            count += 1
                            if max_lines and max_lines > 0 and count >= max_lines:
                                break
                    else:
                        return {"error": "Unsupported preview type"}
                except Exception as e:
                    return {"error": f"Preview failed: {e}"}
                return {
                    "path": path,
                    "ext": ext,
                    "rows": int(rows_total or 0),
                    "S": int(s_cnt or 0),
                    "F": int(f_cnt or 0),
                    "W": int(w_cnt or 0),
                    "lines": lines,
                }

            def preview_file_range(self, file_id: int, offset: int = 0, limit: int = 500):
                """Return a range of preview lines for virtualized rendering. If limit<=0, return metadata and total only."""
                # Lookup path and ext
                con = sqlite3.connect(DB_FILE)
                cur = con.cursor()
                cur.execute(
                    "SELECT original_path, ext FROM files WHERE id=?",
                    (file_id,),
                )
                row = cur.fetchone(); con.close()
                if not row:
                    return {"error": "File not found in DB"}
                path, ext = row
                if not path or not os.path.exists(path):
                    return {"error": "File not found on disk"}
                total = 0
                lines = []
                off = max(0, int(offset or 0))
                lim = int(limit or 0)
                try:
                    if ext.lower() == ".txt":
                        with try_open(path)[0] as f:
                            # First pass: count total
                            for total, _ in enumerate(f, start=1):
                                pass
                        if lim <= 0:
                            return {"ext": ext, "total": total, "lines": []}
                        # Second pass: fetch window
                        with try_open(path)[0] as f2:
                            for i, raw in enumerate(f2, start=1):
                                if i <= off:
                                    continue
                                try:
                                    text = raw if isinstance(raw, str) else raw.decode("utf-8", errors="ignore")
                                except Exception:
                                    text = str(raw)
                                text = text.rstrip("\n\r")
                                if not text:
                                    continue
                                kind = classify_count_line(text) or classify_text_line(text) or "INFO"
                                lines.append({"ln": i, "text": text, "kind": kind})
                                if len(lines) >= lim:
                                    break
                    elif ext.lower() == ".csv":
                        # Count total lines
                        with try_open(path)[0] as f:
                            total = sum(1 for _ in f)
                        if lim <= 0:
                            return {"ext": ext, "total": total, "lines": []}
                        with try_open(path)[0] as f2:
                            reader = csv.reader(f2)
                            header = None
                            for i, rowv in enumerate(reader, start=1):
                                if i == 1:
                                    header = rowv
                                    # include header only on the first page
                                    if off <= 1 and len(lines) < lim:
                                        lines.append({"ln": 1, "text": ", ".join(header), "kind": "INFO"})
                                    continue
                                if i <= off:
                                    continue
                                kind = classify_csv_row(header or [], rowv) or "INFO"
                                sample = ", ".join(rowv)
                                if len(sample) > 200:
                                    sample = sample[:200] + "…"
                                lines.append({"ln": i, "text": sample, "kind": kind})
                                if len(lines) >= lim:
                                    break
                    else:
                        return {"error": "Unsupported preview type"}
                except Exception as e:
                    return {"error": f"Preview range failed: {e}"}
                return {"ext": ext, "total": total, "lines": lines}

            # Manual processing with pause/resume/stop and status reporting
            def manual_start(self, src_dir: str, success_dir: str, from_ddmmyy: str, to_ddmmyy: str):
                if getattr(self, 'manual_running', False):
                    return {"error": "Already running"}
                if not src_dir:
                    return {"error": "Select source folder"}
                if not success_dir:
                    return {"error": "Select SUCCESS folder"}
                df = parse_ddmmyy(from_ddmmyy) if from_ddmmyy else None
                dt = parse_ddmmyy(to_ddmmyy) if to_ddmmyy else None
                if df and dt and dt < df:
                    df, dt = dt, df
                if dt and (dt.hour, dt.minute, dt.second) == (0, 0, 0):
                    dt = datetime(dt.year, dt.month, dt.day, 23, 59, 59)
                run_dir = create_success_run_dir(success_dir, "MANUAL")
                sid = db_start_session(src_dir, run_dir, df.isoformat() if df else None, dt.isoformat() if dt else None)
                files = list(App.list_target_files(App, src_dir, df, dt))
                state = {
                    "sid": sid,
                    "run_dir": run_dir,
                    "src": src_dir,
                    "df": from_ddmmyy or "",
                    "dt": to_ddmmyy or "",
                    "files": files,
                    "i": 0,
                    "processed": 0,
                    "total": len(files),
                    "rows": 0,
                    "S": 0, "F": 0, "W": 0,
                    "t0": time.perf_counter(),
                    "per_file": [],
                }
                self.manual_state = state
                self.manual_running = True
                self.manual_paused = False

                def loop():
                    sess_started_at = datetime.now().isoformat(timespec="seconds")
                    ctx = {"mode": "MANUAL", "session_started_at": sess_started_at, "source_dir": src_dir}
                    try:
                        while self.manual_running and state["i"] < state["total"]:
                            if getattr(self, 'manual_paused', False):
                                time.sleep(0.2); continue
                            path, mtime, ext = state["files"][state["i"]]
                            t1 = time.perf_counter()
                            st = App.process_file(App, state["sid"], run_dir, path, mtime, ext, ctx)
                            dt_sec = max(0.0, time.perf_counter() - t1)
                            state["per_file"].append(dt_sec)
                            # Update EMA for faster-reacting ETA
                            ema = state.get("ema")
                            alpha = 0.3
                            state["ema"] = (alpha * dt_sec + (1 - alpha) * ema) if isinstance(ema, (int, float)) else dt_sec
                            state["processed"] += 1
                            state["i"] += 1
                            state["rows"] += st.get("total", 0)
                            state["S"] += st.get("success", 0)
                            state["F"] += st.get("failed", 0)
                            state["W"] += st.get("skipped", 0)
                        # done
                    finally:
                        if state["i"] >= state["total"]:
                            self.manual_running = False
                            self.manual_paused = False
                            try:
                                self._tick += 1
                            except Exception:
                                pass

                self.manual_thread = threading.Thread(target=loop, daemon=True)
                self.manual_thread.start()
                return {"ok": True, "sid": sid, "total": len(files)}

            def manual_pause(self):
                if not getattr(self, 'manual_running', False):
                    return {"error": "Not running"}
                self.manual_paused = True
                return {"ok": True, "sid": (self.manual_state or {}).get("sid")}

            def manual_resume(self):
                if not getattr(self, 'manual_running', False):
                    return {"error": "Not running"}
                self.manual_paused = False
                return {"ok": True}

            def manual_stop(self):
                # Stop definitively
                self.manual_running = False
                self.manual_paused = False
                return {"ok": True}

            def manual_status(self):
                st = getattr(self, 'manual_state', None) or {}
                running = bool(getattr(self, 'manual_running', False))
                paused = bool(getattr(self, 'manual_paused', False))
                processed = int(st.get("processed", 0))
                total = int(st.get("total", 0))
                elapsed = 0.0
                try:
                    t0 = float(st.get("t0") or 0.0)
                    if t0:
                        elapsed = time.perf_counter() - t0
                except Exception:
                    elapsed = 0.0
                rem = max(0, total - processed)
                per = st.get("per_file", [])
                ema = st.get("ema")
                avg = (sum(per) / len(per)) if per else None
                baseline = ema if isinstance(ema, (int, float)) else avg
                eta = (rem * baseline) if (baseline and running and not paused) else None
                state = 'idle'
                if running and paused:
                    state = 'paused'
                elif running:
                    state = 'working'
                elif processed and processed >= total and total > 0:
                    state = 'done'
                return {
                    "state": state,
                    "sid": st.get("sid"),
                    "processed": processed,
                    "total": total,
                    "elapsed": elapsed,
                    "eta": eta,
                }

            # Update overall status for a file from the preview (UI fix-up)
            def update_file_status(self, file_id: int, overall: str):
                overall = (overall or '').strip().upper()
                if overall not in ("SUCCESS", "FAILED", "SKIPPED/WARNING", "UNKNOWN"):
                    return {"error": "Invalid status"}
                try:
                    con = sqlite3.connect(DB_FILE)
                    cur = con.cursor()
                    cur.execute("UPDATE files SET overall_status=? WHERE id=?", (overall, file_id))
                    con.commit(); con.close()
                    try:
                        self._tick += 1
                    except Exception:
                        pass
                    return {"ok": True}
                except Exception as e:
                    return {"error": str(e)}

            def get_preview_confirm_pref(self):
                try:
                    v = settings_get("preview_no_confirm", "0")
                    return {"noConfirm": (str(v) == '1')}
                except Exception:
                    return {"noConfirm": False}

            def set_preview_confirm_pref(self, noConfirm: bool):
                try:
                    settings_set("preview_no_confirm", "1" if noConfirm else "0")
                    return {"ok": True}
                except Exception:
                    return {"ok": False}

            def get_perf(self):
                try:
                    import psutil  # type: ignore
                except Exception:
                    return {"cpu": None, "ram": None, "total": None, "proc": None}
                try:
                    cpu = psutil.cpu_percent(interval=0.2)
                    vm = psutil.virtual_memory()
                    proc = psutil.Process(os.getpid())
                    rss = getattr(proc.memory_info(), 'rss', None)
                    return {
                        "cpu": float(cpu),
                        "ram": int(vm.used),
                        "total": int(vm.total),
                        "proc": int(rss or 0),
                    }
                except Exception:
                    return {"cpu": None, "ram": None, "total": None, "proc": None}

            # Background-on-exit safeguard: settings persistence and close handling
            def get_close_pref(self):
                try:
                    dont = settings_get("close_dont_ask", "0")
                    dflt = settings_get("close_default", "background")
                    return {"dontAsk": (str(dont) == "1"), "default": dflt}
                except Exception:
                    return {"dontAsk": False, "default": "background"}

            def set_close_pref(self, dontAsk: bool, default_action: str | None = None):
                try:
                    settings_set("close_dont_ask", "1" if dontAsk else "0")
                    if default_action in ("background", "stop"):
                        settings_set("close_default", default_action)
                    return {"ok": True}
                except Exception:
                    return {"ok": False}

            def is_auto_running(self):
                try:
                    return {"running": bool(self.auto_running)}
                except Exception:
                    return {"running": False}

        api = WebAPI()
        index = str(WEB_DIR.joinpath("index.html"))
        if not os.path.exists(index):
            # Fallback to Tk if assets missing
            app = App()
            app.mainloop()
            return 0
        window = webview.create_window(
            APP_NAME,
            index,
            js_api=api,
            width=1360,
            height=900,
            confirm_close=True
        )

        
        def on_closing():
            # Show an in-UI dark dialog informing Auto will turn OFF on close
            try:
                if getattr(api, 'auto_running', False):
                    try:
                        webview.evaluate_js(
                            window,
                            (
                                "window.__showCloseConfirm && "
                                "window.__showCloseConfirm(true)"
                            ),
                        )
                    except Exception:
                        pass
                    # cancel now; JS will call api.confirm_close_now() then close
                    return False
            except Exception:
                pass
            return True

        try:
            window.events.closing += on_closing  # type: ignore[attr-defined]
        except Exception:
            pass

    webview.start()
    return 0

    # (headless handled at the start of main)

    # Tkinter fallback UI
    app = App()
    app.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
