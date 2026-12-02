"""
PG Restore - the worker engine: connection test, restore and backup.

No GUI code here. The engine reports to whoever created it through an `emit` callback:

    ("log", text, tag)                   one line of tool output (tag: "err", "warn" or None)
    ("info", text)                       a message from the app itself
    ("status", text)                     the short status line
    ("done", ok, title, message, extra)  the operation finished (extra: dict, e.g. {"reveal": path})
"""

import gzip
import os
import re
import shutil
import subprocess
import threading
import time

from pgcore import (
    ERR_RE,
    NO_WINDOW,
    FORMAT_LABELS,
    BACKUP_FORMATS,
    FilteredSql,
    backup_hint,
    build_dump_cmd,
    connection_hint,
    detect_format,
    find_tool,
    hint_for,
    human_size,
    human_time,
    locate_tool,
    make_restore_list,
    mask,
    path_size,
    prepare_url,
    tool_env,
    verify_backup,
)

WARN_RE = re.compile(r"\bWARNING:|: warning:")


class Engine:
    def __init__(self, emit):
        self.emit = emit
        self.proc = None
        self.cancelled = False
        self.err_lines = []
        self.conn_env = {}

    # ------------------------------------------------------------- control
    def reset(self):
        self.cancelled = False
        self.err_lines = []

    def cancel(self):
        self.cancelled = True
        p = self.proc
        if p and p.poll() is None:
            try:
                p.terminate()
            except OSError:
                pass

    # ------------------------------------------------------------- plumbing
    def _line(self, line: str):
        tag = None
        if ERR_RE.search(line):
            self.err_lines.append(line)
            tag = "err"
        elif WARN_RE.search(line):
            tag = "warn"
        self.emit(("log", line, tag))

    def run(self, cmd, feed_factory=None) -> int:
        """Run a command, streaming its output to the log. Returns the exit code."""
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE if feed_factory else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=NO_WINDOW,
            env=tool_env(self.conn_env),
        )
        proc = self.proc

        if feed_factory:

            def feeder():
                try:
                    with feed_factory() as src:
                        while True:
                            chunk = src.read(1024 * 1024)
                            if not chunk:
                                break
                            proc.stdin.write(chunk)
                except (BrokenPipeError, OSError):
                    pass
                finally:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass

            threading.Thread(target=feeder, daemon=True).start()

        for raw in iter(proc.stdout.readline, b""):
            line = raw.decode("utf-8", errors="replace").rstrip()
            if line:
                self._line(line)
        return proc.wait()

    def _run_gzip(self, cmd, out_part: str, level: int = 6) -> int:
        """pg_dump writes plain SQL to stdout; compress it into out_part while it streams."""
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=NO_WINDOW,
            env=tool_env(self.conn_env),
        )
        proc = self.proc
        write_errors = []

        def pump():
            try:
                with gzip.open(out_part, "wb", compresslevel=level) as gz:
                    shutil.copyfileobj(proc.stdout, gz, 1024 * 1024)
            except OSError as e:
                write_errors.append(str(e))
                try:
                    proc.terminate()
                except OSError:
                    pass

        t = threading.Thread(target=pump, daemon=True)
        t.start()
        for raw in iter(proc.stderr.readline, b""):
            line = raw.decode("utf-8", errors="replace").rstrip()
            if line:
                self._line(line)
        t.join()
        code = proc.wait()
        if write_errors:
            self._line(f"pg_dump: error: could not write the output file: {write_errors[0]}")
            return code or 1
        return code

    def prepare(self, url: str) -> str:
        """Prepare the URL for the command-line tools (SSL, password via environment)."""
        cli_url, extra, notes = prepare_url(url)
        self.conn_env = extra
        for n in notes:
            self.emit(("info", n))
        return cli_url

    def connect_test(self, psql: str, url: str, attempts: int = 3) -> bool:
        self.emit(("status", "Testing connection…"))
        err = ""
        for i in range(attempts):
            res = subprocess.run(
                [psql, url, "-X", "-w", "-Atc", "SELECT current_database() || ' @ ' || split_part(version(), ',', 1)"],
                capture_output=True,
                creationflags=NO_WINDOW,
                env=tool_env(self.conn_env),
            )
            out = res.stdout.decode("utf-8", "replace").strip()
            err = res.stderr.decode("utf-8", "replace").strip()
            if res.returncode == 0:
                self.emit(("info", f"Connected: {out}"))
                return True
            low = err.lower()
            transient = any(
                s in low
                for s in (
                    "timeout",
                    "timed out",
                    "could not connect",
                    "connection refused",
                    "terminating connection",
                    "starting up",
                    "server closed the connection",
                )
            )
            if transient and i < attempts - 1 and not self.cancelled:
                self.emit(("info", "Couldn't connect yet - retrying in 4 s (a cloud database may be waking up)…"))
                time.sleep(4)
                continue
            break
        self.emit(("log", mask(f"Connection failed: {err}"), "err"))
        hint = connection_hint(err)
        if hint:
            self.emit(("info", hint))
        return False

    def _done(self, ok: bool, title: str, msg: str, extra: dict = None):
        self.emit(("done", ok, title, msg, extra or {}))

    def _first_error_detail(self, hinter) -> str:
        if not self.err_lines:
            return ""
        first = mask(self.err_lines[0]).strip()[:500]
        detail = f"\n\nFirst error:\n{first}"
        hint = hinter(first)
        if hint:
            detail += f"\n\nWhat it usually means:\n{hint}"
        return detail

    # --------------------------------------------------------------- test
    def test(self, url: str):
        try:
            psql = find_tool("psql")
            if self.connect_test(psql, self.prepare(url)):
                self._done(True, "Connection OK", "Connection OK\nThe database is reachable.")
            else:
                self._done(False, "Connection failed", "Connection failed\nSee the log for details.")
        except Exception as e:  # noqa: BLE001
            self._done(False, "Error", f"Error\n{e}")

    # ------------------------------------------------------------- restore
    def restore(self, path: str, url: str, clean: bool, keep_going: bool = False, cloud: bool = False):
        self.err_lines = []
        tmp_list = None
        started = time.time()
        try:
            fmt = detect_format(path)
            self.emit(("info", f"File: {path}"))
            self.emit(("info", f"Format: {FORMAT_LABELS.get(fmt, fmt)}"))
            self.emit(("info", f"Database: {mask(url)}"))

            psql = find_tool("psql")
            cli_url = self.prepare(url)
            is_archive = fmt in ("custom", "tar", "directory")
            pg_restore = find_tool("pg_restore") if is_archive else None

            if not self.connect_test(psql, cli_url):
                self._done(False, "Connection failed", "Connection failed\nSee the log for details.")
                return

            self.emit(("status", "Restoring…"))
            filt = None
            if is_archive:
                cmd = [pg_restore, "--dbname", cli_url, "--no-owner", "--no-privileges", "--no-password", "--verbose"]
                if not keep_going:
                    cmd.append("--single-transaction")
                if clean:
                    cmd += ["--clean", "--if-exists"]
                if cloud:
                    tmp_list, skipped = make_restore_list(pg_restore, path, tool_env(self.conn_env))
                    if tmp_list:
                        cmd += ["--use-list", tmp_list]
                        if skipped:
                            self.emit(("info", f"Cloud-friendly mode left out {skipped} item(s) managed databases don't allow (extension comments / built-in schema)."))
                cmd.append(path)
                code = self.run(cmd)
            else:
                holder = {}

                def opener():
                    raw = gzip.open(path, "rb") if fmt == "gzip-sql" else open(path, "rb")
                    if cloud:
                        holder["f"] = FilteredSql(raw)
                        return holder["f"]
                    return raw

                if clean:
                    self.emit(("info", "Note: 'Drop existing objects' only works with .dump files, so it is ignored for a plain .sql file."))
                cmd = [psql, cli_url, "-X", "-w"]
                if not keep_going:
                    cmd += ["-v", "ON_ERROR_STOP=1", "--single-transaction"]
                cmd += ["-f", "-"]
                code = self.run(cmd, feed_factory=opener)
                filt = holder.get("f")
                if filt and filt.skipped:
                    self.emit(("info", f"Cloud-friendly mode skipped {filt.skipped} owner/permission statement(s)."))

            n_err = len(self.err_lines)
            detail = self._first_error_detail(hint_for)
            took = human_time(time.time() - started)

            if self.cancelled:
                if keep_going:
                    note = "Restore cancelled\nSome changes may already have been applied."
                else:
                    note = "Restore cancelled\nNothing was committed (single transaction)."
                self._done(False, "Cancelled", note)
            elif code == 0 and not (keep_going and n_err):
                self._done(True, "Done", f"Restore completed successfully\nYour database has been restored (took {took}).")
            elif keep_going and n_err and code in (0, 1):
                self._done(
                    True,
                    "Finished with errors",
                    f"Restore finished with {n_err} error(s)\n"
                    "The rest of the backup was loaded. Many errors (owners, permissions, objects "
                    f"that already exist) are harmless - check the log.{detail}",
                )
            else:
                if keep_going:
                    effect = "The restore stopped early, so some changes may have been applied."
                else:
                    effect = "Nothing was changed because the restore ran as a single transaction."
                self._done(False, "Restore failed", f"Restore failed (exit code {code})\n{effect}{detail}")
        except Exception as e:  # noqa: BLE001
            self._done(False, "Error", f"Error\n{e}")
        finally:
            if tmp_list:
                try:
                    os.remove(tmp_list)
                except OSError:
                    pass

    # -------------------------------------------------------------- backup
    @staticmethod
    def _remove(path: str):
        try:
            if os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
            elif os.path.exists(path):
                os.remove(path)
        except OSError:
            pass

    def backup(self, url: str, fmt: str, out_path: str, content: str = "all", portable: bool = True):
        """Back the database up into out_path. The file is written under a temporary name and only
        moved into place when pg_dump succeeded, so a failed or cancelled backup leaves nothing behind."""
        self.err_lines = []
        part = out_path + ".part"
        started = time.time()
        stop_ticker = threading.Event()
        try:
            pg_dump = find_tool("pg_dump")
            psql = find_tool("psql")
            self.emit(("info", f"Database: {mask(url)}"))
            self.emit(("info", f"Format: {BACKUP_FORMATS[fmt][3]}"))
            self.emit(("info", f"Saving to: {out_path}"))

            cli_url = self.prepare(url)
            if not self.connect_test(psql, cli_url):
                self._done(False, "Connection failed", "Connection failed\nSee the log for details.")
                return

            try:
                os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
            except OSError as e:
                self._done(False, "Can't save here", f"Can't save the backup there\nThe folder couldn't be created or isn't writable:\n{os.path.dirname(out_path)}\n\n{e.strerror or e}")
                return
            self._remove(part)
            jobs = min(4, os.cpu_count() or 2)
            cmd = build_dump_cmd(pg_dump, cli_url, fmt, part, content, portable, jobs)
            if fmt == "directory":
                self.emit(("info", f"Dumping with {jobs} parallel jobs."))

            self.emit(("status", "Backing up…"))

            def ticker():
                while not stop_ticker.wait(0.8):
                    size = path_size(part)
                    self.emit(("status", f"Backing up…  {human_size(size)} written · {human_time(time.time() - started)}"))

            threading.Thread(target=ticker, daemon=True).start()
            code = self._run_gzip(cmd, part) if fmt == "gzip" else self.run(cmd)
            stop_ticker.set()

            if self.cancelled:
                self._done(False, "Cancelled", "Backup cancelled\nNo backup file was created.")
                return
            if code != 0:
                detail = self._first_error_detail(backup_hint)
                self._done(False, "Backup failed", f"Backup failed (exit code {code})\nNo backup file was created.{detail}")
                return

            # verify before moving it into place
            self.emit(("status", "Verifying the backup…"))
            ok, vmsg = True, ""
            pg_restore, _src = locate_tool("pg_restore")
            if fmt in ("custom", "directory") and not pg_restore:
                vmsg = "(not verified: pg_restore not found)"
            else:
                ok, vmsg = verify_backup(pg_restore, part, fmt, tool_env(self.conn_env))
            self.emit(("info" if ok else "log", vmsg, None if ok else "err"))

            self._remove(out_path)
            os.replace(part, out_path)
            size = path_size(out_path)
            took = human_time(time.time() - started)
            extra = {"reveal": out_path}
            if ok:
                self._done(True, "Backup complete", f"Backup completed\nSaved {human_size(size)} in {took}.\n\n{out_path}\n\n{vmsg}", extra)
            else:
                self._done(
                    False,
                    "Backup needs checking",
                    f"Backup written, but it could not be verified\nThe file was saved, but check it before you rely on it.\n\n{out_path}\n\n{vmsg}",
                    extra,
                )
        except Exception as e:  # noqa: BLE001
            self._done(False, "Error", f"Error\n{e}")
        finally:
            stop_ticker.set()
            self._remove(part)
