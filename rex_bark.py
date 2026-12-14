"""Forward Rex desktop notifications to Bark on macOS."""
import argparse
import getpass
import http.client
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

LABEL = "local.rex-bark"
AGENT = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")


def notification(line, bell=False):
    try:
        outer = json.loads(line)
        event = outer["payload"]["event"]
        block = event["payload"]
        if (outer["type"] != "session_event" or event["type"] != "block_event"
                or block["creator_name"] != "com.superlogical.terminal"):
            return
        if block["name"] == "bell" and bell:
            return "Rex", "Terminal bell"
        if block["name"] == "desktop_notification":
            data = block["payload"]
            title, body = data.get("title", ""), data.get("body", "")
            if isinstance(title, str) and isinstance(body, str) and (title or body):
                return title[:150] or "Rex", body[:700] or "Rex"
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def push(server, key, title, body):
    data = json.dumps(dict(device_key=key, title=title, body=body, group="Rex"),
                      ensure_ascii=False).encode()
    req = urllib.request.Request(server + "/push", data, {"Content-Type": "application/json"})
    with urllib.request.build_opener(NoRedirect).open(req, timeout=10) as response:
        if json.loads(response.read(65536))["code"] != 200:
            raise ValueError("Bark rejected push")


def forward(lines, send, bell):
    recent = {}
    for line in lines:
        msg = notification(line, bell)
        if not msg:
            continue
        now = time.monotonic()
        identity = (json.loads(line)["payload"]["event"]["payload"].get("block_id"), msg)
        if not isinstance(identity[0], (str, type(None))):
            continue
        recent = {k: t for k, t in recent.items() if now - t < 3}
        if identity in recent:
            continue
        try:
            send(*msg)
            recent[identity] = time.monotonic()
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException, RecursionError) as error:
            print("Push failed:", type(error).__name__, file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "test", "run"])
    parser.add_argument("server")
    parser.add_argument("--bell", action="store_true")
    parser.add_argument("--rex", default=shutil.which("rex"))
    args = parser.parse_args()
    server = args.server.rstrip("/")
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:[0-9]{1,5})?", server):
        parser.error("Invalid server")
    url = urlsplit(server)
    if url.port == 0 or not (url.scheme == "https" and url.hostname and not
            (url.username or url.password or url.query or url.fragment or url.path)):
        parser.error("Expected HTTPS origin")
    account = ["-a", server, "-s", LABEL]
    if args.action == "install":
        if not args.rex or not os.path.isabs(args.rex):
            parser.error("Rex executable required")
        key = getpass.getpass("Bark device key: ")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", key):
            parser.error("Invalid key format")
        command = ["add-generic-password", "-U", *account, "-w", key]
        subprocess.run(["/usr/bin/security", "-i"], input=" ".join(command)+"\n",
                       text=True, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if read_key(account) != key:
            sys.exit("Keychain verification failed")
        dest = Path.home() / "Library/Application Support" / LABEL / "rex_bark.py"
        dest.parent.mkdir(parents=True, exist_ok=True)
        if not dest.exists() or not dest.samefile(__file__):
            shutil.copyfile(__file__, dest)
        argv = [sys.executable, str(dest), "run", server, "--rex", args.rex]
        if args.bell:
            argv.append("--bell")
        AGENT.parent.mkdir(parents=True, exist_ok=True)
        AGENT.write_bytes(plistlib.dumps(dict(Label=LABEL, ProgramArguments=argv,
                                             KeepAlive=True, ThrottleInterval=10,
                                             StandardErrorPath=str(dest.with_name("errors.log")))))
        domain = f"gui/{os.getuid()}"
        subprocess.run(["launchctl", "bootout", domain+"/"+LABEL], stderr=subprocess.DEVNULL)
        subprocess.run(["launchctl", "bootstrap", domain, str(AGENT)], check=True)
        return
    key = read_key(account)
    if args.action == "test":
        push(server, key, "Rex", "Bark connection test")
        print("Bark accepted the notification")
        return
    with subprocess.Popen([args.rex, "events", "--all", "--json", "--autostart=false"],
                          stdout=subprocess.PIPE) as proc:
        forward(proc.stdout, lambda *msg: push(server, key, *msg), args.bell)


def read_key(account):
    return subprocess.check_output(["/usr/bin/security", "find-generic-password",
                                    *account, "-w"], text=True).strip()


if __name__ == "__main__":
    main()
