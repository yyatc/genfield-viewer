"""Публикация локального журнала узоров в репозиторий GitHub.

Журнал ведётся локально (genfield-links.txt), а этот модуль дописывает новые
строки в файл внутри репозитория, чтобы он был доступен там же, где Pages.
Публикация идемпотентна: повторный запуск ничего не добавит и не создаст
лишних коммитов.

Настройки берутся из переменных окружения:
    GITHUB_TOKEN / GH_TOKEN        токен с правом contents:write (иначе gh auth token)
    GENFIELD_REPO                  репозиторий, по умолчанию yyatc/genfield-viewer
    GENFIELD_BRANCH                ветка, по умолчанию main
    GENFIELD_JOURNAL_PATH          путь файла в репозитории, по умолчанию journal/genfield-links.txt
    GENFIELD_PUBLISH_INTERVAL      период публикации при запуске сервера, секунды (900)

Запуск вручную:
    python genfield_publish.py            — опубликовать один раз
    python genfield_publish.py --watch    — публиковать периодически
"""

import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
JOURNAL = ROOT / "genfield-links.txt"
API = "https://api.github.com"

DEFAULT_REPO = os.environ.get("GENFIELD_REPO", "yyatc/genfield-viewer")
DEFAULT_BRANCH = os.environ.get("GENFIELD_BRANCH", "main")
DEFAULT_PATH = os.environ.get("GENFIELD_JOURNAL_PATH", "journal/genfield-links.txt")
INTERVAL = int(os.environ.get("GENFIELD_PUBLISH_INTERVAL", "900"))

# Тот же формат, что проверяет genfield_start.py, — в репозиторий не попадёт мусор.
LINK = re.compile(
    r"https://yyatc\.github\.io/genfield-viewer/viewer\.html"
    r"#p=[A-Za-z0-9_-]{18}&n=[1-9][0-9]*"
)


def get_token():
    token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    if token:
        return token
    try:
        done = subprocess.run(
            ["gh", "auth", "token"], capture_output=True, text=True, timeout=20
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if done.returncode == 0:
        return done.stdout.strip()
    return ""


def _request(method, url, token, payload=None):
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "genfield-publisher",
        "X-GitHub-Api-Version": "2022-11-28",
        "Authorization": f"Bearer {token}",
    }
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    return urllib.request.urlopen(request, timeout=45)


def local_links(path=None):
    """Уникальные валидные ссылки из локального журнала, в порядке появления."""
    path = JOURNAL if path is None else Path(path)
    try:
        text = path.read_text("utf-8", errors="replace")
    except OSError:
        return []
    seen, rows = set(), []
    for line in text.splitlines():
        line = line.strip()
        if line and LINK.fullmatch(line) and line not in seen:
            seen.add(line)
            rows.append(line)
    return rows


def remote_state(repo, branch, remote_path, token):
    """Существующие строки файла в репозитории и его sha (sha=None, если файла нет)."""
    url = f"{API}/repos/{repo}/contents/{remote_path}?ref={branch}"
    try:
        with _request("GET", url, token) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return [], None
        raise
    raw = base64.b64decode(payload.get("content") or "")
    rows = [line.strip() for line in raw.decode("utf-8", "replace").splitlines()]
    return [line for line in rows if line], payload.get("sha")


def publish_once(repo=None, branch=None, remote_path=None, token=None):
    """Дописать новые ссылки в репозиторий. Возвращает число добавленных строк."""
    repo = repo or DEFAULT_REPO
    branch = branch or DEFAULT_BRANCH
    remote_path = remote_path or DEFAULT_PATH
    token = token if token is not None else get_token()
    if not token:
        raise RuntimeError(
            "no token: set GITHUB_TOKEN or run gh auth login"
        )

    wanted = local_links()
    if not wanted:
        return 0

    rows, sha = remote_state(repo, branch, remote_path, token)
    published = set(rows)
    added = [link for link in wanted if link not in published]
    if not added:
        return 0

    merged = rows + added
    content = ("\n".join(merged) + "\n").encode("utf-8")
    payload = {
        "message": f"Журнал: +{len(added)} записей (всего {len(merged)})",
        "content": base64.b64encode(content).decode("ascii"),
        "branch": branch,
    }
    if sha:
        payload["sha"] = sha
    with _request("PUT", f"{API}/repos/{repo}/contents/{remote_path}", token, payload):
        pass
    return len(added)


def watch(on_result=None):
    """Публиковать периодически, не падая на сетевых ошибках."""
    while True:
        try:
            count = publish_once()
            if on_result:
                on_result(count, None)
        except Exception as error:  # сеть, права, лимиты — пробуем позже
            if on_result:
                on_result(0, error)
        time.sleep(INTERVAL)


def report(count, error):
    """Сообщение в консоль. Только ASCII: cp1251-консоль Windows ломает кириллицу."""
    if error is not None:
        print(f"[journal] publish deferred: {error}", flush=True)
    elif count:
        print(f"[journal] published new links: {count}", flush=True)


def main(argv):
    if "--watch" in argv[1:]:
        try:
            watch(report)
        except KeyboardInterrupt:
            return 0
        return 0
    try:
        count = publish_once()
    except Exception as error:
        print(f"Publish failed: {error}", file=sys.stderr)
        return 1
    print(f"Published new links: {count}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
