"""Forward Rex notifications and agent status to Bark on macOS."""
import argparse
import getpass
import hashlib
import http.client
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import plistlib
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import quote, urlsplit

VERSION = "1.3.0"
STORE_URL = "https://apps.apple.com/app/id6813649254"
LABEL = "local.rex-bark"
HOME = Path.home() / "Library/Application Support" / LABEL
AGENT = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
CONFIG = HOME / "settings.json"
SOUNDS = {"question": "minuet", "done": "chime", "stop": "alarm",
          "notification": "bell", "bell": "bell"}
DEFAULTS = {"sounds": SOUNDS, "url": "", "icons": True, "bell": False}
ICONS = "https://raw.githubusercontent.com/hwajin-me/rex-bark/v1.1.0/icons/"
FAILURES = (OSError, ValueError, KeyError, TypeError, http.client.HTTPException,
            RecursionError, subprocess.SubprocessError)


AGENTS = {"claude": "Claude Code", "claude code": "Claude Code", "agy": "agy",
          "codex": "Codex", "omp": "OMP", "oh-my-pi": "OMP", "antigravity": "agy"}
AGENT_NAME = re.compile(r"\b(claude code|claude|codex|agy|omp|oh-my-pi|antigravity)\b", re.I)
LABELS = {"done": "완료", "stop": "중단", "question": "입력 요청",
          "notification": "알림", "bell": "벨"}
COMPLETIONS = {"Claude Code": "Claude Code가 이번 응답을 마쳤습니다.",
               "Codex": "Codex가 요청 처리를 마쳤습니다.",
               "agy": "agy가 이번 작업을 마쳤습니다.",
               "OMP": "OMP가 이번 실행을 마쳤습니다."}


def clean(text, limit):
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", text)
    text = " ".join(text.split())
    text = "".join(c for c in text if c.isprintable() or c == "\u200d")
    return text if len(text) <= limit else text[:limit-1].rstrip() + "…"


def classify(text):
    text = re.sub(r"\b(?:0|no)\s+(?:errors?|failed|failures?)\b", "", text, flags=re.I)
    if re.search(r'\?|질문|승인|입력 필요|\b(question[s]?|permission|approval|waiting for (your )?input|needs your)\b', text, re.I):
        return "question"
    if re.search(r'중단|정지|실패|\b(stop(ped)?|interrupt(ed)?|failed|error|cancelled|canceled)\b', text, re.I):
        return "stop"
    if re.search(r'완료|종료|마쳤|끝났|\b(done|completed?|finished|ready|success)\b', text, re.I):
        return "done"
    return "notification"


def parse(line, bell=False):
    try:
        outer = json.loads(line)
        envelope = outer["payload"]
        event = envelope["event"]
        block = event["payload"]
        if (outer["type"] != "session_event" or event["type"] != "block_event"
                or block["creator_name"] != "com.superlogical.terminal"):
            return
        sid, bid = envelope.get("session_id", ""), block.get("block_id", "")
        name, data = block["name"], block.get("payload", {})
        app = ""
        if name == "program_status_changed":
            record = data["record"]
            state = record["state"]
            kind = {"blocked": "question", "error": "stop", "done": "done"}.get(state)
            if not kind:
                return
            app = record.get("effective_app") or record.get("app", "")
            title = record.get("title") or record.get("kind") or ("error" if state == "error" else "")
            body = record.get("msg") or ""
        elif name == "desktop_notification":
            title, body = data.get("title", ""), data.get("body", "")
            if not (title or body):
                return
            kind = classify(title + " " + body)
        elif name == "bell" and bell:
            title, body, kind = "Rex", "Terminal bell", "bell"
        else:
            return
        if all(isinstance(v, str) for v in (sid, bid, title, body, app)):
            return sid, bid, kind, clean(title, 150), clean(body, 700), clean(app, 48)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return


def lookup(rex, *args):
    return json.loads(subprocess.check_output(
        [rex, *args, "--autostart=false"], timeout=2, stderr=subprocess.DEVNULL))


def context(rex, sid, bid, app):
    session, pane = sid[-6:] or "Rex", bid[-6:] or "Terminal"
    if sid.startswith("session:") and bid.startswith("block:"):
        try:
            view = lookup(rex, "session", "inspect", sid, "--json")
            session = view.get("label") or session
            for window in view["windows"]:
                for layer in window["layers"]:
                    for block in layer["blocks"]:
                        if block["block_id"] == bid:
                            label = block.get("label")
                            if label and label.lower() not in ("shell", "terminal"):
                                pane = label + " · " + pane
                            elif window.get("label"):
                                pane = window["label"] + " · " + pane
            if not app:
                proc = lookup(rex, "block", "call", "-s", sid, "-b", bid, "process")
                fg = proc.get("foreground") or {}
                app = fg.get("name", "")
                if app in ("node", "bun", "python", "python3"):
                    script = Path(fg.get("script") or app)
                    found = AGENT_NAME.search(str(script))
                    app = found[0] if found else script.stem
        except FAILURES:
            pass
    return clean(session, 50), clean(pane, 42), clean(app or "", 48)


def render(item, rex, settings):
    sid, bid, kind, title, body, app = item
    session, pane, app = context(rex, sid, bid, app)
    title, body = clean(title, 150), clean(body, 700)
    match = AGENT_NAME.search(app)
    if not match and app.lower() in ("", "shell", "bash", "zsh", "node", "bun", "cli", "index", "rex"):
        match = AGENT_NAME.match(title) or AGENT_NAME.match(body)
    agent = AGENTS[match[0].lower()] if match else app or "Rex"
    label = LABELS[kind]
    if kind == "question":
        label = {"permission": "승인 요청", "auth": "인증 요청"}.get(title.lower(), label)
    if kind == "stop" and title.lower() == "error":
        label = "오류"
    task = title
    prefix = AGENT_NAME.match(task)
    if prefix and AGENTS[prefix[0].lower()] == agent:
        task = task[prefix.end():].lstrip(" :·—-")
    generic = {"done", "completed", "task completed", "finished", "완료", "작업 완료",
               "question", "blocked", "permission", "auth", "stop", "error", "notification"}
    if task.casefold().strip(".! ") in generic:
        task = ""
    if not task and kind != "bell" and sid.startswith("session:") and bid.startswith("block:") and rex:
        try:
            terminal = lookup(rex, "block", "call", "-s", sid, "-b", bid, "title")
            candidate = clean(terminal.get("title") or "", 100)
            if candidate.casefold() not in generic | {agent.casefold(), session.casefold()}:
                task = candidate
        except FAILURES:
            pass
    if body.casefold() in {task.casefold(), title.casefold()} and task:
        body = ""
    if kind == "done" and body.casefold().strip(".! ") in {"", "done", "completed", "task completed", "finished", "완료", "작업 완료"}:
        body = COMPLETIONS.get(agent, f"{agent} 작업이 완료되었습니다.")
    if not body:
        body = {"question": "입력을 기다리고 있습니다.", "stop": "실행이 중단되었습니다."}.get(kind, title or label)
    payload = dict(title=clean(f"{agent} · {label} · {task or session}", 150),
                   subtitle=f"{session} · {pane}" if task else pane,
                   body=body, group="Rex · " + session, sound=settings["sounds"][kind])
    if settings["icons"]:
        index = hashlib.sha256((sid + "/" + bid).encode()).digest()[0] % 8
        payload["icon"] = ICONS + str(index) + ".png"
    if settings["url"]:
        payload["url"] = settings["url"].replace("{session}", quote(sid, safe="")).replace(
            "{pane}", quote(bid, safe=""))
    return payload


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def push(server, key, **payload):
    data = json.dumps(dict(device_key=key, **payload)).encode()
    req = urllib.request.Request(server + "/push", data, {"Content-Type": "application/json"})
    with urllib.request.build_opener(NoRedirect).open(req, timeout=10) as response:
        if json.loads(response.read(65536))["code"] != 200:
            raise ValueError("Bark rejected push")


def deliver(server, key, payload):
    for attempt in range(2):
        try:
            return push(server, key, **payload)
        except (urllib.error.URLError, ConnectionError) as error:
            if attempt or isinstance(error, urllib.error.HTTPError) and error.code < 500:
                raise
            time.sleep(1)


def forward(lines, send, bell, recent=None):
    if recent is None:
        recent = {}
    for line in lines:
        item = parse(line, bell)
        if not item:
            continue
        now = time.monotonic()
        while recent and now - next(iter(recent.values())) >= 3:
            recent.pop(next(iter(recent)))
        if item in recent:
            continue
        try:
            send(item)
        except queue.Full:
            logging.warning("Notification queue full")
            continue
        if len(recent) >= 256:
            recent.pop(next(iter(recent)))
        recent[item] = now


def run(rex, server, key, settings):
    pending = queue.Queue(64)

    def worker():
        while True:
            item = pending.get()
            try:
                deliver(server, key, render(item, rex, settings))
            except Exception as error:
                logging.warning("Delivery failed: %s", type(error).__name__)

    threading.Thread(target=worker, daemon=True).start()
    delay, recent = 1, {}
    while True:
        started = time.monotonic()
        try:
            with subprocess.Popen([rex, "events", "--all", "--json", "--autostart=false"],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
                forward(proc.stdout, pending.put_nowait, settings["bell"], recent)
        except OSError:
            logging.warning("Rex unavailable")
        if time.monotonic() - started > 30:
            delay = 1
        time.sleep(delay)
        delay = min(delay * 2, 60)


def account(server):
    return ["-a", server, "-s", LABEL]


def read_key(server):
    return subprocess.check_output(["/usr/bin/security", "find-generic-password",
                                    *account(server), "-w"], text=True,
                                   stderr=subprocess.DEVNULL, timeout=15).strip()


def atomic(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
    os.replace(tmp.name, path)


def domain():
    return f"gui/{os.getuid()}"


def stop():
    job = domain() + "/" + LABEL
    for _ in range(15):
        if subprocess.run(["launchctl", "print", job], capture_output=True).returncode:
            return
        subprocess.run(["launchctl", "bootout", job], capture_output=True)
        time.sleep(.2)
    sys.exit("Cannot stop LaunchAgent")


def install(rex, server, settings):
    dest = HOME / "rex_bark.py"
    python = sys.executable
    for candidate in ("/opt/homebrew/bin/python3", "/usr/local/bin/python3"):
        if Path(candidate).exists() and os.path.samefile(candidate, python):
            python = candidate
            break
    argv = [python, str(dest), "run", server, "--rex", rex]
    plist = plistlib.dumps(dict(Label=LABEL, ProgramArguments=argv, KeepAlive=True,
                                 ThrottleInterval=30, ProcessType="Background"))
    stop()
    atomic(dest, Path(__file__).read_bytes())
    atomic(CONFIG, json.dumps(settings, indent=2).encode())
    atomic(AGENT, plist)
    for _ in range(5):
        if not subprocess.run(["launchctl", "bootstrap", domain(), str(AGENT)],
                              capture_output=True).returncode:
            return
        time.sleep(.5)
    sys.exit("LaunchAgent bootstrap failed")


def uninstall(server, keep_key):
    stop()
    if not keep_key:
        result = subprocess.run(["/usr/bin/security", "delete-generic-password",
                                 *account(server)], capture_output=True)
        if result.returncode not in (0, 44):
            sys.exit("Keychain removal failed. Retry or use --keep-key.")
    AGENT.unlink(missing_ok=True)
    for name in ("rex_bark.py", "settings.json", "errors.log", "errors.log.1"):
        (HOME / name).unlink(missing_ok=True)
    if HOME.exists() and not any(HOME.iterdir()):
        HOME.rmdir()


def configure(args, parser):
    settings = dict(DEFAULTS)
    if CONFIG.exists():
        settings.update(json.loads(CONFIG.read_text()))
    settings["sounds"] = dict(SOUNDS, **settings.get("sounds", {}))
    for value in args.sound:
        kind, _, sound = value.partition("=")
        if kind not in SOUNDS or not re.fullmatch("[A-Za-z0-9_-]{1,64}", sound):
            parser.error("Expected --sound question=minuet or another known event")
        settings["sounds"][kind] = sound
    for name in ("url", "icons", "bell"):
        if getattr(args, name) is not None:
            settings[name] = getattr(args, name)
    if args.tap is not None:
        settings["url"] = STORE_URL if args.tap == "store" else ""
    url = settings.setdefault("url", "")
    if url:
        parts = urlsplit(url)
        if (not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", url)
                or parts.scheme in ("javascript", "data", "file", "http")
                or (parts.scheme == "https" and not parts.hostname)
                or parts.username or parts.password or any(c.isspace() for c in url)):
            parser.error("Use an HTTPS or app link without credentials")
    return settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("action", choices=["install", "test", "run", "uninstall", "notify"])
    parser.add_argument("server", nargs="?")
    parser.add_argument("--bell", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--icons", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--sound", action="append", default=[], metavar="EVENT=NAME")
    tap = parser.add_mutually_exclusive_group()
    tap.add_argument("--tap", choices=["store", "none"],
                     help="Open Rex's App Store page or omit the link")
    tap.add_argument("--url", help="App URL with optional {session} and {pane}")
    parser.add_argument("--keep-key", action="store_true")
    parser.add_argument("--reuse-key", action="store_true")
    parser.add_argument("--event", choices=SOUNDS, default="notification")
    parser.add_argument("--title", default="", help="Task title for notify or test")
    parser.add_argument("--message")
    parser.add_argument("--app", default="")
    parser.add_argument("--rex", default=shutil.which("rex"))
    args = parser.parse_args()
    previous = None
    if AGENT.exists():
        previous = plistlib.loads(AGENT.read_bytes())["ProgramArguments"][3]
    server = (args.server or previous or "").rstrip("/")
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:[0-9]{1,5})?", server):
        parser.error("Expected HTTPS origin")
    try:
        if urlsplit(server).port == 0:
            raise ValueError
    except ValueError:
        parser.error("Invalid port")
    if previous and previous != server and args.action in ("install", "uninstall"):
        parser.error("Uninstall the existing origin before switching servers")
    if args.action == "uninstall":
        uninstall(server, args.keep_key)
        return
    if args.action == "run":
        logging.basicConfig(handlers=[RotatingFileHandler(HOME / "errors.log",
                            maxBytes=131072, backupCount=1)], format="%(asctime)s %(message)s")
    settings = configure(args, parser)
    if args.action == "install":
        if not args.rex or not os.path.isabs(args.rex) or not os.access(args.rex, os.X_OK):
            parser.error("Rex executable required")
        if not args.reuse_key:
            key = getpass.getpass("Bark device key: ")
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", key):
                parser.error("Invalid key format")
            command = ["add-generic-password", "-U", *account(server), "-w", key]
            subprocess.run(["/usr/bin/security", "-i"], input=" ".join(command)+"\n",
                           text=True, check=True, capture_output=True)
            if read_key(server) != key:
                sys.exit("Keychain verification failed")
        else:
            read_key(server)
        install(args.rex, server, settings)
        return
    key = read_key(server)
    if args.action == "run":
        run(args.rex, server, key, settings)
        return
    bid = os.getenv("REX_BLOCK", "")
    sid = lookup(args.rex, "session", "inspect", bid, "--json")["session_id"] if bid and args.rex else ""
    message = args.message or ("Bark connection test" if args.action == "test" else "")
    item = (sid, bid, args.event, args.title, message, args.app)
    push(server, key, **render(item, args.rex, settings))
    print("Bark accepted the notification")


if __name__ == "__main__":
    main()
