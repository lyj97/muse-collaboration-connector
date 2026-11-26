"""Call the connector without putting its token in shell history or process arguments."""

import argparse
import json
from pathlib import Path
import sys
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

from app import DEFAULT_DATA


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward the bearer credential to a redirected host.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--actor", choices=["codex", "muse"], required=True)
    parser.add_argument("--base-url", default="http://127.0.0.1:8787")
    parser.add_argument("--credentials", type=Path, default=DEFAULT_DATA / "tokens.json")
    parser.add_argument("method", choices=["GET", "POST"])
    parser.add_argument("path", help="API path, for example /v1/tasks?assignee=muse&status=queued")
    parser.add_argument("--body-file", type=Path, help="JSON request file; use - to read stdin")
    args = parser.parse_args()
    parsed = urlsplit(args.base_url)
    if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost")):
        parser.error("Use HTTPS for remote connections")
    if not args.path.startswith("/") or args.path.startswith("//"):
        parser.error("path must be an API path")
    token = json.loads(args.credentials.read_text())[args.actor]
    body = None
    if args.body_file:
        raw = sys.stdin.read() if str(args.body_file) == "-" else args.body_file.read_text()
        body = json.dumps(json.loads(raw), ensure_ascii=False).encode()
    request = Request(args.base_url.rstrip("/") + args.path, data=body, method=args.method,
                      headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    try:
        with build_opener(NoRedirect).open(request, timeout=30) as response:
            print(json.dumps(json.load(response), ensure_ascii=False, indent=2))
    except HTTPError as error:
        print(f"HTTP {error.code}: {error.read().decode()}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
