"""
PG Restore - core logic (no GUI code in here, so it can be tested on its own).

Connection URLs, provider detection, error hints, backup-format detection, the
pg_dump command builder, the PostgreSQL tool lookup and the settings file.
"""

import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import unquote, urlsplit, urlunsplit

APP_NAME = "PG Restore"
APP_VERSION = "2.0.1"
APP_AUTHOR = "AziF"

IS_WIN = os.name == "nt"
NO_WINDOW = subprocess.CREATE_NO_WINDOW if IS_WIN else 0

URL_PLACEHOLDER = "postgresql://user:password@host:5432/dbname"

# ----------------------------------------------------------------- helpers


def mask(text: str) -> str:
    """Hide passwords inside postgres:// URLs."""
    return re.sub(r"(://[^:/@\s]+:)[^@\s]+@", r"\1****@", text)


def app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def resource_path(*parts: str) -> str:
    """Path to a bundled resource (works from source and from the PyInstaller build)."""
    base = getattr(sys, "_MEIPASS", None) or os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, *parts)


def human_size(n: float) -> str:
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def human_time(seconds: float) -> str:
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds} s"
    m, s = divmod(seconds, 60)
    if m < 60:
        return f"{m} min {s:02d} s"
    h, m = divmod(m, 60)
    return f"{h} h {m:02d} min"


def path_size(path: str) -> int:
    """Size of a file, or the total size of a folder. 0 if it doesn't exist (yet)."""
    try:
        if os.path.isdir(path):
            total = 0
            for root, _dirs, files in os.walk(path):
                for f in files:
                    try:
                        total += os.path.getsize(os.path.join(root, f))
                    except OSError:
                        pass
            return total
        return os.path.getsize(path)
    except OSError:
        return 0


ERR_RE = re.compile(r"\b(ERROR|FATAL):|pg_restore: error|pg_dump: error|\bpsql: error")


def hint_for(err: str) -> str:
    """Plain-language explanation for the most common restore errors."""
    low = err.lower()
    if "already exists" in low:
        return (
            "The target database already contains some of these objects. Restore into an empty "
            "database, or tick 'Ignore errors and continue'. For .dump files you can also tick "
            "'Drop existing objects'."
        )
    if "transaction_timeout" in low or "unrecognized configuration parameter" in low:
        return (
            "The backup uses a setting this server doesn't recognise (usually because the backup "
            "was made by a newer PostgreSQL than the target server). This is normally harmless: "
            "tick 'Ignore errors and continue'."
        )
    if "role" in low and "does not exist" in low:
        return (
            "The backup refers to a database user (role) that doesn't exist on the target. Tick "
            "'Ignore errors and continue' to skip the owner/permission statements, or create the role first."
        )
    if "extension" in low and ("not available" in low or "permission denied" in low):
        return "The backup needs an extension that the target server doesn't provide or that you aren't allowed to create."
    if "permission denied" in low:
        return "The database user in the URL doesn't have enough rights for this restore."
    if "syntax error" in low:
        return (
            "A statement in the file couldn't be parsed. Check that it is a complete plain SQL "
            "backup (not cut off, not another format)."
        )
    if "invalid command" in low:
        return "The file contains a psql command that this psql version doesn't understand."
    return ""


def backup_hint(err: str) -> str:
    """Plain-language explanation for the most common backup (pg_dump) errors."""
    low = err.lower()
    if "server version mismatch" in low or "aborting because of server version" in low:
        return (
            "The database server is newer than the bundled pg_dump, which refuses to back it up. "
            "Rebuild the app with pg_dump.exe / psql.exe / pg_restore.exe from the same (or a newer) "
            "PostgreSQL version as the server."
        )
    if "permission denied" in low:
        return (
            "The database user in the URL isn't allowed to read some objects. Use the owner / "
            "admin user, or a role with read access to every schema you want in the backup."
        )
    if "too many connections" in low or "remaining connection slots" in low:
        return "The server has no free connections. Close other clients, or use a format other than 'Folder' (it opens several connections)."
    if "could not open output file" in low or "no space left" in low or "could not write" in low:
        return "The backup file couldn't be written. Check that the folder exists, is writable and the disk isn't full."
    if "prepared statement" in low or "pgbouncer" in low:
        return "This looks like a pooled connection. Use the direct (non-pooled) connection string for backups."
    return ""


# ------------------------------------------------- remote / cloud database support


def is_remote(host: str) -> bool:
    """True for public hosts; False for localhost, LAN addresses and docker service names."""
    h = (host or "").strip().lower()
    if not h or ("." not in h and ":" not in h):
        return False
    try:
        ip = ipaddress.ip_address(h)
        return not (ip.is_private or ip.is_loopback or ip.is_link_local)
    except ValueError:
        return not h.endswith((".local", ".internal", ".lan", ".localdomain"))


def prepare_url(url: str):
    """Return (url_for_the_tools, extra_env, notes).

    - the password is moved into PGPASSWORD, so it isn't visible in the process list
      (this also copes with an unencoded '@' in the password)
    - sslmode=require is added for remote hosts when the URL doesn't set an SSL mode
    """
    notes = []
    try:
        p = urlsplit(url)
        host = p.hostname or ""
        port = p.port
    except ValueError:
        return url, {}, notes  # unusual URL: leave it to libpq
    if "," in p.netloc.rpartition("@")[2]:
        return url, {}, notes  # multi-host URL: leave it alone
    env = {}
    if p.password is not None:
        env["PGPASSWORD"] = unquote(p.password)
    hostpart = f"[{host}]" if ":" in host else host
    if port:
        hostpart += f":{port}"
    netloc = (p.username + "@" if p.username else "") + hostpart
    query = p.query
    keys = {kv.split("=", 1)[0].lower() for kv in query.split("&") if kv}
    if is_remote(host) and "sslmode" not in keys:
        query += ("&" if query else "") + "sslmode=require"
        notes.append("Remote host detected: SSL is required (sslmode=require added).")
    return urlunsplit((p.scheme, netloc, p.path, query, p.fragment)), env, notes


def db_name_from_url(url: str) -> str:
    """The database name at the end of a connection URL ('' if there is none)."""
    try:
        return unquote(urlsplit(url).path.lstrip("/")).strip()
    except ValueError:
        return ""


def provider_info(url: str):
    """Recognise popular hosted PostgreSQL providers. Returns (name or None, [warnings])."""
    try:
        p = urlsplit(url)
        host = (p.hostname or "").lower()
        port = p.port
    except ValueError:
        return None, []
    name, notes = None, []
    if host.endswith("neon.tech"):
        name = "Neon"
        if "-pooler" in host:
            notes.append(
                "This is Neon's pooled connection. For restores and backups use the direct connection "
                "(the same host without '-pooler')."
            )
    elif "supabase" in host:
        name = "Supabase"
        if port == 6543:
            notes.append(
                "Port 6543 is Supabase's transaction pooler, which is unreliable for restores and backups. "
                "Use the Session pooler (port 5432) or the direct connection."
            )
        if host.startswith("db.") and host.endswith(".supabase.co"):
            notes.append(
                "Supabase's direct host is IPv6-only unless you have the IPv4 add-on. If it won't "
                "connect, use the Session pooler connection string instead."
            )
    elif host.endswith("aivencloud.com"):
        name = "Aiven"
    elif host.endswith("prisma.io") or "prisma-data.net" in host:
        name = "Prisma Postgres"
    elif host.endswith("render.com"):
        name = "Render"
    elif host.endswith(("rlwy.net", "railway.app")):
        name = "Railway"
    elif host.endswith("rds.amazonaws.com"):
        name = "AWS RDS"
    elif host.endswith("postgres.database.azure.com"):
        name = "Azure Database for PostgreSQL"
    elif host.endswith("ondigitalocean.com"):
        name = "DigitalOcean"
    return name, notes


def connection_hint(err: str) -> str:
    low = err.lower()
    if "password authentication failed" in low or "authentication failed" in low:
        return (
            "Wrong user name or password. Copy the connection string again from your provider's "
            "dashboard (some providers show the password only once)."
        )
    if "could not translate host name" in low or "name or service not known" in low or "no such host" in low:
        return (
            "The host name couldn't be found. Check the URL. Supabase's direct host "
            "(db.<project>.supabase.co) is IPv6-only: on an IPv4 network use the Session pooler string."
        )
    if "no pg_hba.conf entry" in low:
        return "The server refused this connection (SSL setting or IP allow-list). Check the provider's network settings."
    if "timeout expired" in low or "timed out" in low or "connection refused" in low:
        return "Couldn't reach the server. Check host and port, your internet/VPN/firewall, and the provider's IP allow-list."
    if "database" in low and "does not exist" in low:
        return "That database name doesn't exist on the server. Check the last part of the URL."
    if "ssl" in low and ("not support" in low or "required" in low or "certificate" in low):
        return (
            "SSL problem. For a server that has no SSL add ?sslmode=disable to the URL; "
            "for certificate errors try sslmode=require."
        )
    return ""


# ----------------------------------------------------------------- restore helpers

LIST_SKIP_RE = re.compile(r"^\d+;\s+\d+\s+\d+\s+(COMMENT - EXTENSION |COMMENT - SCHEMA public |SCHEMA - public )")


def make_restore_list(pg_restore: str, path: str, env: dict):
    """Cloud-friendly mode for dump files: write a restore list that leaves out the items
    managed databases don't let you touch (extension comments, the built-in public schema).
    Returns (list_file_path or None, number_of_items_skipped)."""
    res = subprocess.run([pg_restore, "-l", path], capture_output=True, creationflags=NO_WINDOW, env=env)
    if res.returncode != 0:
        return None, 0
    lines, skipped = [], 0
    for line in res.stdout.decode("utf-8", errors="replace").splitlines():
        if LIST_SKIP_RE.match(line):
            skipped += 1
            lines.append(";" + line)  # a leading ';' comments the entry out
        else:
            lines.append(line)
    fd, list_path = tempfile.mkstemp(suffix=".list", prefix="pgrestore_")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    return list_path, skipped


_SKIP_SQL = re.compile(
    rb"^(ALTER\s[^;]*\sOWNER\s+TO\s|GRANT\s|REVOKE\s|ALTER\s+DEFAULT\s+PRIVILEGES\s|"
    rb"SET\s+SESSION\s+AUTHORIZATION\s|COMMENT\s+ON\s+EXTENSION\s)",
    re.IGNORECASE,
)
_COPY_FROM_STDIN = re.compile(rb"^COPY\s.+\sFROM\s+stdin", re.IGNORECASE)
_CREATE_SCHEMA = re.compile(rb"^(CREATE\s+SCHEMA\s+)(?!IF\s+NOT\s+EXISTS)", re.IGNORECASE)


class FilteredSql:
    """File-like wrapper that drops owner/permission statements from a plain SQL dump.

    Skipped statements are replaced by empty lines, so line numbers in error messages
    still match the original file. COPY data blocks are never touched.
    """

    def __init__(self, raw):
        self.raw = raw
        self.in_copy = False
        self.skipping = False
        self.skipped = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.raw.close()

    def _process(self, line: bytes) -> bytes:
        if self.in_copy:
            if line.rstrip(b"\r\n") == b"\\.":
                self.in_copy = False
            return line
        if self.skipping:  # continuation of a multi-line statement being skipped
            if b";" in line:
                self.skipping = False
            return b"\n"
        if _COPY_FROM_STDIN.match(line):
            self.in_copy = True
            return line
        if _SKIP_SQL.match(line):
            self.skipped += 1
            self.skipping = b";" not in line
            return b"\n"
        return _CREATE_SCHEMA.sub(rb"\1IF NOT EXISTS ", line, count=1)

    def read(self, size: int = 1 << 20) -> bytes:
        out, n = [], 0
        while n < size:
            line = self.raw.readline()
            if not line:
                break
            res = self._process(line)
            out.append(res)
            n += len(res)
        return b"".join(out)


# ----------------------------------------------------------- PostgreSQL tools


def tool_dirs() -> list:
    """Folders (next to the app) where bundled PostgreSQL tools are looked up."""
    base = app_dir()
    return [
        os.path.join(base, "pgsql", "bin"),
        os.path.join(base, "pgsql"),
        os.path.join(base, "bin"),
        base,
    ]


def locate_tool(name: str):
    """Return (path, source) where source is 'bundled' or 'system'; (None, None) if missing."""
    for d in tool_dirs():
        exe = shutil.which(name, path=d)
        if exe:
            return exe, "bundled"
    exe = shutil.which(name)
    if exe:
        return exe, "system"
    return None, None


def find_tool(name: str) -> str:
    exe, _ = locate_tool(name)
    if not exe:
        extra = ""
        if name == "pg_dump":
            extra = " (pg_dump.exe is needed for backups; it sits next to psql.exe in the PostgreSQL bin folder)"
        raise RuntimeError(
            f"'{name}' was not found{extra}.\n\n"
            "Copy the PostgreSQL client tools into the 'pgsql\\bin' folder next to this app "
            "(psql.exe, pg_restore.exe, pg_dump.exe and all the .dll files from the same bin folder)."
        )
    return exe


def tool_env(extra: dict = None) -> dict:
    """Environment for child processes: bundled tool folders first on PATH."""
    env = os.environ.copy()
    dirs = [d for d in tool_dirs() if os.path.isdir(d)]
    env["PATH"] = os.pathsep.join(dirs + [env.get("PATH", "")])
    env.setdefault("PGCONNECT_TIMEOUT", "30")  # cloud databases can take a while to wake up
    if extra:
        env.update(extra)
    return env


def tool_version(path: str) -> str:
    """'18.6' from 'psql (PostgreSQL) 18.6'; '' if it can't be read."""
    try:
        res = subprocess.run([path, "--version"], capture_output=True, creationflags=NO_WINDOW, env=tool_env(), timeout=15)
        m = re.search(r"(\d+(?:\.\d+)?)", res.stdout.decode("utf-8", "replace"))
        return m.group(1) if m else ""
    except (OSError, subprocess.SubprocessError):
        return ""


TOOLS = ("psql", "pg_restore", "pg_dump")


def tools_summary():
    """Returns (level, text): level is 'ok', 'info' or 'warn'. Blocking (runs the tools), call from a thread."""
    found = {n: locate_tool(n) for n in TOOLS}
    missing = [n for n, (p, _) in found.items() if not p]
    if "psql" in missing or "pg_restore" in missing:
        return "warn", "PostgreSQL tools missing (" + ", ".join(missing) + "). Put them in the 'pgsql\\bin' folder next to this app."
    ver = tool_version(found["psql"][0])
    ver_txt = f" v{ver}" if ver else ""
    sources = {s for p, s in found.values() if p}
    where = "bundled" if sources == {"bundled"} else "system PATH" if sources == {"system"} else "bundled + system"
    if "pg_dump" in missing:
        return "warn", f"Restore tools OK ({where}{ver_txt}), but pg_dump is missing, so backups are unavailable. Add pg_dump.exe to 'pgsql\\bin'."
    return "ok", f"PostgreSQL tools{ver_txt} ({where})"


def detect_format(path: str) -> str:
    """directory | custom | tar | gzip-sql | sql"""
    if os.path.isdir(path):
        return "directory"
    with open(path, "rb") as f:
        head = f.read(512)
    if head.startswith(b"PGDMP"):
        return "custom"
    if head[:2] == b"\x1f\x8b":
        return "gzip-sql"
    if len(head) >= 262 and head[257:262] == b"ustar":
        return "tar"
    return "sql"


FORMAT_LABELS = {
    "custom": "Custom archive (pg_dump -Fc)",
    "tar": "Tar archive (pg_dump -Ft)",
    "directory": "Directory dump (pg_dump -Fd)",
    "gzip-sql": "Compressed plain SQL (.sql.gz)",
    "sql": "Plain SQL script",
}


# ------------------------------------------------------------------- backups

# key -> (label shown in the UI, file extension, description)
BACKUP_FORMATS = {
    "custom": (
        "Custom archive (.dump) · recommended",
        ".dump",
        "Compressed, includes everything and restores fast. Lets you restore only parts later. "
        "Restores with this app or pg_restore.",
        "Custom archive",
    ),
    "plain": (
        "Plain SQL script (.sql)",
        ".sql",
        "Human-readable text. Works with any PostgreSQL tool, but files are large.",
        "Plain SQL script",
    ),
    "gzip": (
        "Compressed SQL script (.sql.gz)",
        ".sql.gz",
        "The same readable SQL, gzip-compressed. Much smaller than .sql.",
        "Compressed SQL script",
    ),
    "directory": (
        "Folder, parallel (big databases)",
        "",
        "Fastest for big databases: dumps several tables at once into a folder.",
        "Folder (parallel)",
    ),
}

BACKUP_CONTENT = {
    "all": ("Structure + data", None),
    "schema": ("Structure only", "--schema-only"),
    "data": ("Data only", "--data-only"),
}


def safe_filename(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return name or "database"


def suggest_backup_name(url: str, fmt: str) -> str:
    """'mydb_2026-12-02_0350.dump' style file name."""
    base = safe_filename(db_name_from_url(url) or "database")
    stamp = time.strftime("%Y-%m-%d_%H%M")
    return f"{base}_{stamp}{BACKUP_FORMATS[fmt][1]}"


def normalize_backup_name(name: str, fmt: str) -> str:
    """Make sure the file name ends with the right extension for the chosen format."""
    name = safe_filename(name)
    if fmt == "directory":
        return name
    low = name.lower()
    for ext in (".sql.gz", ".dump", ".backup", ".sql", ".gz"):
        if low.endswith(ext):
            name = name[: -len(ext)]
            break
    return (name or "database") + BACKUP_FORMATS[fmt][1]


def build_dump_cmd(
    pg_dump: str,
    cli_url: str,
    fmt: str,
    out_path: str,
    content: str = "all",
    portable: bool = True,
    jobs: int = 1,
    level: int = 6,
) -> list:
    """The pg_dump command line for a backup. For the 'gzip' format pg_dump writes to stdout
    (the app compresses it), for every other format it writes straight to out_path."""
    cmd = [pg_dump, "--dbname", cli_url, "--no-password", "--verbose"]
    if fmt == "custom":
        cmd += ["--format=custom", f"--compress={level}"]
    elif fmt == "directory":
        cmd += ["--format=directory", f"--compress={level}", f"--jobs={max(1, jobs)}"]
    else:  # plain, gzip
        cmd += ["--format=plain"]
    if portable:
        cmd += ["--no-owner", "--no-privileges"]
    flag = BACKUP_CONTENT.get(content, BACKUP_CONTENT["all"])[1]
    if flag:
        cmd.append(flag)
    if fmt != "gzip":
        cmd += ["--file", out_path]
    return cmd


def verify_backup(pg_restore: str, path: str, fmt: str, env: dict):
    """Quick sanity check of a finished backup. Returns (ok, message)."""
    try:
        if fmt in ("custom", "directory"):
            res = subprocess.run([pg_restore, "-l", path], capture_output=True, creationflags=NO_WINDOW, env=env)
            if res.returncode != 0:
                return False, "pg_restore could not read the archive: " + res.stderr.decode("utf-8", "replace").strip()[:300]
            items = sum(1 for ln in res.stdout.decode("utf-8", "replace").splitlines() if ln and not ln.startswith(";"))
            return True, f"Archive verified ({items} objects)"
        if fmt == "gzip":
            import gzip

            with gzip.open(path, "rb") as f:
                while f.read(1 << 20):
                    pass  # reads everything: checks the gzip CRC
            return True, "Compressed file verified"
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            f.seek(max(0, size - 4096))
            tail = f.read().decode("utf-8", "replace")
        if "PostgreSQL database dump complete" in tail:
            return True, "SQL script verified (complete)"
        return True, "SQL script written (no completion marker found, which is normal for older pg_dump)"
    except Exception as e:  # noqa: BLE001
        return False, f"Verification failed: {e}"


def reveal_in_folder(path: str):
    """Open the file manager with the backup selected."""
    try:
        if IS_WIN:
            if os.path.isdir(path):
                os.startfile(path)  # noqa: S606
            else:
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R", path])
        else:
            subprocess.Popen(["xdg-open", path if os.path.isdir(path) else os.path.dirname(path)])
    except OSError:
        pass


def default_backup_dir() -> str:
    for cand in ("Downloads", "Documents"):
        p = os.path.join(os.path.expanduser("~"), cand)
        if os.path.isdir(p):
            return p
    return os.path.expanduser("~")


# ------------------------------------------------------------------ settings


def settings_path() -> str:
    if IS_WIN:
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "PG Restore", "settings.json")


def load_settings() -> dict:
    try:
        with open(settings_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data: dict):
    """Best effort: a settings file that can't be written must never break the app."""
    try:
        p = settings_path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except OSError:
        pass
