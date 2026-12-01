import json
import os
import re
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    import genfield_publish            # необязательный модуль публикации журнала
except ImportError:
    genfield_publish = None

ROOT = Path(__file__).resolve().parent
PAGE = ROOT / "genfield_exhibition_log.html"
JOURNAL = ROOT / "genfield-links.txt"
VIEWER_LINK = re.compile(
    r"https://yyatc\.github\.io/genfield-viewer/viewer\.html"
    r"#p=[A-Za-z0-9_-]{18}&n=[1-9][0-9]*"
)
journal_lock = threading.Lock()
WARNING = (
    "ВНИМАНИЕ: для взаимодействия не используйте сеть Wi-Fi ДВФУ —\n"
    "она блокирует доступ к странице по QR-коду.\n"
    "Отключите Wi-Fi и перейдите на мобильный интернет."
)


class InstallationHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
            return
        if self.path != "/":
            self.send_error(404)
            return
        try:
            page = PAGE.read_bytes()
        except OSError:
            self.send_error(500, "Installation HTML unavailable")
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self):
        if self.path != "/journal":
            self.send_error(404)
            return
        expected_origin = f"http://127.0.0.1:{self.server.server_port}"
        if self.headers.get("Origin") != expected_origin:
            self.send_error(403)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 512:
                raise ValueError
            link = json.loads(self.rfile.read(size))
            if not isinstance(link, str) or not VIEWER_LINK.fullmatch(link):
                raise ValueError
        except (ValueError, UnicodeError):
            self.send_error(400, "Invalid pattern link")
            return

        try:
            with journal_lock, JOURNAL.open("a+b") as log:
                if log.tell():
                    log.seek(-1, os.SEEK_END)
                    if log.read(1) != b"\n":
                        log.write(b"\n")
                log.write(link.encode("ascii") + b"\n")
                log.flush()
                os.fsync(log.fileno())
        except OSError:
            self.send_error(500, "Could not append to the journal")
            return
        self.send_response(204)
        self.end_headers()

    def log_request(self, code="-", size="-"):
        if str(code).startswith(("4", "5")):
            super().log_request(code, size)


def publish_loop(interval=None):
    """Периодически досылать новые строки журнала в репозиторий."""
    interval = interval or genfield_publish.INTERVAL
    if not genfield_publish.get_token():
        print(
            "[journal] publishing disabled: set GITHUB_TOKEN or run gh auth login",
            flush=True,
        )
        return
    target = f"{genfield_publish.DEFAULT_REPO}@{genfield_publish.DEFAULT_BRANCH}"
    print(f"[journal] publishing to {target} every {interval}s", flush=True)
    while True:
        try:
            genfield_publish.report(genfield_publish.publish_once(), None)
        except Exception as error:              # сеть, права, лимиты — повторим позже
            genfield_publish.report(0, error)
        threading.Event().wait(interval)


def publish_final(timeout=10.0):
    """Последняя попытка публикации при выходе, не дольше timeout секунд."""
    if genfield_publish is None:
        return
    done = threading.Event()

    def attempt():
        try:
            genfield_publish.report(genfield_publish.publish_once(), None)
        except Exception as error:
            genfield_publish.report(0, error)
        finally:
            done.set()

    threading.Thread(target=attempt, daemon=True).start()
    done.wait(timeout)


def main():
    if not PAGE.is_file():
        raise SystemExit(f"Missing HTML: {PAGE}")
    try:
        JOURNAL.touch(exist_ok=True)
    except OSError as error:
        raise SystemExit(f"Cannot open journal {JOURNAL}: {error}") from error

    with ThreadingHTTPServer(("127.0.0.1", 0), InstallationHandler) as server:
        address = f"http://127.0.0.1:{server.server_port}/"
        print(f"Installation: {address}\nJournal: {JOURNAL}\nCtrl+C to stop.", flush=True)
        print(WARNING, flush=True)
        threading.Thread(target=webbrowser.open, args=(address,), daemon=True).start()
        if genfield_publish is not None and os.environ.get("GENFIELD_PUBLISH", "1") != "0":
            threading.Thread(target=publish_loop, daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            publish_final()


if __name__ == "__main__":
    main()
