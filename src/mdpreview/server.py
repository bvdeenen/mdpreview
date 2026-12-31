"""A live preview of a markdown file in the browser, rendered by pandoc, reloaded on every save.

- The file is rendered by pandoc to a standalone HTML5 page with its math as MathML. pandoc writes to stdout: nothing is
  written beside the file.
- The file, every .md page under its folder a link has opened, the stylesheet, the Lua filters and the included HTML are
  watched. On a change the page is rendered again, and every browser showing it reloads through a server-sent
  event, keeping its scroll position. A change to the stylesheet, a filter or an include reloads every page.
- On request, the line of the markdown file each block starts at is shown in the margin, to point someone else at
  a place in a long document.
- A pandoc error is shown in the page itself, and printed on stderr; the next good render replaces it.
- A column on the left links every markdown file under the folder, by its first level 1 heading, or by its name
  when it has none, leaving out dependency folders such as node_modules and virtual environments. A file added
  or removed, or a title changed, reloads every page.
- Served on 127.0.0.1 only, and only files under the watched file's folder.
- Once a browser has connected, the server stops a few seconds after the last one has gone, unless told to keep
  running. A reload or a link to another page reconnects well within that time.
"""

import argparse
import errno
import html
import os
import queue
import re
import select
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

ASSETS = Path(str(files("mdpreview") / "assets"))
DEFAULT_PORT = 8060
FALLBACK_PORTS = 20  # ports tried after a busy default one, before the system picks a free one
POLL_S = 0.25  # how often the watched files are checked
KEEPALIVE_S = 15  # a comment on every quiet event stream, so no proxy or browser drops it
CLOSED_S = 0.5  # how often a quiet event stream checks whether its browser has gone
GRACE_S = 5  # how long the server waits, once the last browser has gone, before it stops
FILES_S = 2  # how often the folder is searched for markdown files added or removed
MAX_FILES = 2000  # the most markdown files listed, so a huge folder stays quick
SOURCE_LINES = ASSETS / "source-lines.lua"  # the filter that keeps the line each block starts at
SOURCEPOS_FORMATS = ("commonmark", "commonmark_x", "gfm")  # the input formats pandoc can tell source lines of
OWN = "/_mdpreview/"  # the server's own paths, apart from the files it serves
TYPES = {".css": "text/css", ".gif": "image/gif", ".jpeg": "image/jpeg", ".jpg": "image/jpeg",
         ".js": "text/javascript", ".pdf": "application/pdf", ".png": "image/png", ".svg": "image/svg+xml",
         ".webp": "image/webp"}

# Folders the file list never enters: dependencies and caches. Hidden folders (.git, .venv, .tox) are left out too,
# and so is any folder holding a virtual environment, whatever its name.
SKIP_DIRS = {"node_modules", "bower_components", "jspm_packages", "vendor", "site-packages", "__pycache__",
             "__pypackages__", "venv", "virtualenv"}
VENV_MARKS = ("pyvenv.cfg", "conda-meta")

# Keeps the open page's entry in view in the file column, when that column is a sidebar.
FILES_SCRIPT = """<script>
(() => {
  const nav = document.getElementById('mdfiles'), a = nav?.querySelector('a.active');
  if (a && getComputedStyle(nav).position === 'fixed') {
    const n = nav.getBoundingClientRect(), r = a.getBoundingClientRect();
    if (r.top < n.top || r.bottom > n.bottom) nav.scrollTop += r.top - n.top - n.height / 3;
  }
})();
</script>
"""

# The hook added to every page: reload on an event for this page, and come back to where the reader was, once
# the page has loaded.
RELOAD = """<script>
(() => {
  const page = location.pathname, key = 'mdpreview-scroll:' + page;
  const back = () => { const y = sessionStorage.getItem(key); if (y !== null) window.scrollTo(0, +y); };
  window.addEventListener('load', back);
  const events = new EventSource('%sevents?page=' + encodeURIComponent(page));
  events.addEventListener('reload', () => { sessionStorage.setItem(key, window.scrollY); location.reload(); });
})();
</script>
""" % OWN


@dataclass
class Options:
    """How pandoc renders a page: the input format, the stylesheet, the Lua filters and the HTML after the body."""

    source_format: str = "gfm"
    css: Path = ASSETS / "style.css"
    lua_filters: list[Path] = field(default_factory=lambda: [ASSETS / "md-links.lua", ASSETS / "math-compat.lua"])
    after_body: list[Path] = field(default_factory=lambda: [ASSETS / "fit-math.html", ASSETS / "toc.html"])
    toc: bool = True  # a table of contents, shown as a sidebar by the default stylesheet
    toc_depth: int = 4
    files: bool = True  # a column of links to the markdown files under the folder
    line_numbers: bool = False  # the line of the markdown file each block starts at, in the margin

    def filters(self):
        # the source line filter goes first: the others then see the document without the spans around its words
        return [*([SOURCE_LINES] if self.line_numbers else []), *self.lua_filters]

    def assets(self):
        return [self.css, *self.filters(), *self.after_body]


class Pages:
    """The rendered pages, by their markdown file; one is rendered again when it or an asset changes."""

    def __init__(self, root, options):
        self.root, self.options = root, options
        self.lock = threading.Lock()
        self.pages = {}  # markdown path -> (the modification times it was rendered from, html)
        self.listeners = set()  # (page path, queue)
        self.seen = False  # whether a browser has ever listened
        self.last = time.monotonic()  # when a browser was last heard from: a request, or a stream that ended
        self.files = markdown_files(root) if options.files else []
        self.read = {}  # listed path -> (the modification time its title was read at, title)
        self.titles = self.find_titles(self.files)  # listed path -> its first level 1 heading, where it has one

    def heard(self):
        with self.lock:
            self.last = time.monotonic()

    def deserted(self, grace):
        # a browser came, and none has been around for the grace time
        with self.lock:
            return self.seen and not self.listeners and time.monotonic() - self.last > grace

    def stamp(self, md):
        return tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in [md, *self.options.assets()])

    def url(self, md):
        return "/" + md.relative_to(self.root).with_suffix(".html").as_posix()

    def render(self, md):
        o = self.options
        source_format = o.source_format + ("+sourcepos" if o.line_numbers else "")
        cmd = ["pandoc", "-f", source_format, "-t", "html5", "-s", "--mathml", "-c", OWN + "style.css",
               *(["--toc", f"--toc-depth={o.toc_depth}"] if o.toc else []),
               *(f"--include-after-body={p}" for p in o.after_body),
               *(f"--lua-filter={p}" for p in o.filters()),
               f"--metadata=pagetitle:{md.stem}", str(md)]
        try:
            done = subprocess.run(cmd, capture_output=True, text=True)
        except FileNotFoundError:
            return self.failed(md, "pandoc is not on the PATH")
        if done.returncode != 0:
            return self.failed(md, done.stderr)
        page = done.stdout
        at = page.rfind("</body>")
        return page[:at] + RELOAD + page[at:] if at >= 0 else page + RELOAD

    def failed(self, md, why):
        print(f"mdpreview: pandoc failed on {md.name}: {why.strip()}", file=sys.stderr, flush=True)
        name = html.escape(md.name)
        return (f"<!DOCTYPE html><meta charset='utf-8'><title>{name}: pandoc failed</title>"
                f"<h1>pandoc failed on {name}</h1><pre>{html.escape(why)}</pre>{RELOAD}")

    def get(self, md):
        stamp = self.stamp(md)
        with self.lock:
            known = self.pages.get(md)
        if known and known[0] == stamp:
            return known[1]
        page = self.render(md)
        with self.lock:
            self.pages[md] = (stamp, page)
        return page

    def check(self):
        # render every changed page again, then tell its browsers to reload: all of them where an asset changed
        with self.lock:
            known = dict(self.pages)
        for md, (stamp, _) in known.items():
            now = self.stamp(md)
            if now != stamp:
                self.get(md)
                self.tell(None if now[1:] != stamp[1:] else self.url(md))

    def find_titles(self, paths):
        # a file is read again only when it has changed
        read = {}
        for p in paths:
            try:
                at = (self.root / p).stat().st_mtime_ns
            except OSError:
                continue
            known = self.read.get(p)
            read[p] = known if known and known[0] == at else (at, first_title(self.root / p))
        self.read = read
        return {p: title for p, (_, title) in read.items() if title}

    def watch(self):
        searched = time.monotonic()
        while True:
            time.sleep(POLL_S)
            self.check()
            if self.options.files and time.monotonic() - searched >= FILES_S:
                searched = time.monotonic()
                found = markdown_files(self.root)
                titles = self.find_titles(found)
                if found != self.files or titles != self.titles:
                    self.files, self.titles = found, titles
                    self.tell(None)

    def with_files(self, page, md):
        # the file column, put first in the body; left out when the page is the only one
        if len(self.files) < 2:
            return page
        at = page.find("<body")
        at = page.find(">", at) + 1 if at >= 0 else 0
        return page[:at] + "\n" + files_nav(self.files, md.relative_to(self.root).as_posix(), self.titles) + page[at:]

    def tell(self, page):
        with self.lock:
            for wants, q in self.listeners:
                if page is None or wants == page:
                    q.put("reload")


def dependency(folder):
    """Whether the file list leaves the folder out: hidden, a dependency or cache folder, or a virtual environment."""
    return (folder.name.startswith(".") or folder.name in SKIP_DIRS
            or any((folder / mark).exists() for mark in VENV_MARKS))


def markdown_files(root):
    """The markdown files under the folder, as paths relative to it, at most MAX_FILES of them."""
    found = []
    for at, dirs, names in os.walk(root):  # symbolic links to folders are not followed
        folder = Path(at)
        dirs[:] = [d for d in dirs if not dependency(folder / d)]
        found += [(folder / n).relative_to(root).as_posix() for n in names if n.endswith(".md")]
        if len(found) >= MAX_FILES:
            break
    return sorted(found[:MAX_FILES], key=lambda p: [*(f"1{d.lower()}" for d in p.split("/")[:-1]),
                                                   f"0{p.rsplit('/', 1)[-1].lower()}"])


HEADING = re.compile(r" {0,3}#[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$")
UNDERLINE = re.compile(r" {0,3}=+[ \t]*$")
FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")


def first_title(md):
    """The text of the file's first level 1 heading, '# Title' or a line underlined with '=', or None."""
    fence, above = None, ""
    try:
        with open(md, encoding="utf-8", errors="replace") as lines:
            for line in lines:
                line = line.rstrip("\n")
                if m := FENCE.match(line):  # headings inside a code block are not headings
                    if fence is None:
                        fence = m[1]
                    elif m[1][0] == fence[0] and len(m[1]) >= len(fence) and not line.strip(" `~"):
                        fence = None
                    above = ""
                elif fence is None:
                    title = m[1] if (m := HEADING.match(line)) else above if UNDERLINE.match(line) else ""
                    if title := plain(title):
                        return title
                    above = "" if line[:1] in ("#", ">") else line.strip()
    except OSError:
        pass
    return None


def plain(text):
    """A heading without its markup: a link as its text, no emphasis marks or code quotes."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(\*\*|__|\*|`+)(.+?)\1", r"\2", text)
    return html.unescape(re.sub(r"<[^>]+>", "", text)).strip()


def files_nav(paths, current, titles=None):
    """The file column: a tree of links, the folders open along the way to the current page, or all when few.

    A file is shown by its title where it has one, with its name as the tooltip, and by its name otherwise.
    """
    titles = titles or {}
    tree = {}
    for p in paths:
        *dirs, name = p.split("/")
        node = tree
        for d in dirs:
            node = node.setdefault(d + "/", {})
        node[name] = p
    open_all = len(paths) <= 40

    def items(node, prefix):
        out = []
        for name, sub in node.items():
            if isinstance(sub, dict):
                here = prefix + name
                opened = " open" if open_all or current.startswith(here) else ""
                out.append(f'<li class="dir"><details{opened}><summary>{html.escape(name)}</summary>'
                           f"<ul>{items(sub, here)}</ul></details></li>")
            else:
                href = "/" + quote(sub[:-3] + ".html")
                active = ' class="active" aria-current="page"' if sub == current else ""
                title = titles.get(sub)
                tip = f' title="{html.escape(name)}"' if title else ""
                out.append(f'<li><a href="{html.escape(href)}"{active}{tip}>{html.escape(title or name)}</a></li>')
        return "".join(out)

    return f'<nav id="mdfiles" aria-label="Markdown files"><ul>{items(tree, "")}</ul></nav>\n{FILES_SCRIPT}'


def handler(pages, main):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # quiet: the server prints nothing
            pass

        def send(self, body, kind, status=HTTPStatus.OK):
            data = body.encode() if isinstance(body, str) else body
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            pages.heard()
            url = urlparse(self.path)
            path = unquote(url.path)
            if path == "/":
                self.send_response(HTTPStatus.FOUND)
                self.send_header("Location", pages.url(main))
                self.end_headers()
            elif path == OWN + "events":
                self.events(parse_qs(url.query).get("page", [""])[0])
            elif path == OWN + "style.css":
                self.send(pages.options.css.read_bytes(), "text/css; charset=utf-8")
            elif path.endswith(".html") and (md := self.inside(path[:-5] + ".md")) and md.is_file():
                self.send(pages.with_files(pages.get(md), md), "text/html; charset=utf-8")
            elif path.endswith(".md") and (md := self.inside(path)) and md.is_file():  # a link the filter missed
                self.send_response(HTTPStatus.FOUND)
                self.send_header("Location", pages.url(md) + (f"?{url.query}" if url.query else ""))
                self.end_headers()
            elif (file := self.inside(path)) and file.is_file():  # an image or another file beside the page
                self.send(file.read_bytes(), TYPES.get(file.suffix.lower(), "application/octet-stream"))
            else:
                self.send("not found", "text/plain; charset=utf-8", HTTPStatus.NOT_FOUND)

        def inside(self, path):
            # a path under the watched file's folder, never outside it
            file = (pages.root / path.lstrip("/")).resolve()
            return file if file.is_relative_to(pages.root) else None

        def events(self, page):
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            listener = (page, queue.Queue())
            with pages.lock:
                pages.listeners.add(listener)
                pages.seen = True
            try:
                self.wfile.write(b": connected\n\n")
                self.wfile.flush()
                quiet = time.monotonic()
                while True:
                    try:
                        self.wfile.write(f"event: {listener[1].get(timeout=CLOSED_S)}\ndata:\n\n".encode())
                    except queue.Empty:
                        if self.gone():
                            break
                        if time.monotonic() - quiet < KEEPALIVE_S:
                            continue
                        self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    quiet = time.monotonic()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                with pages.lock:
                    pages.listeners.discard(listener)
                    pages.last = time.monotonic()

        def gone(self):
            # a browser that closes its stream makes the socket readable, with nothing left to read
            readable, _, _ = select.select([self.connection], [], [], 0)
            return bool(readable) and not self.connection.recv(1, socket.MSG_PEEK)

    return Handler


def bind(port, make_handler, fallback=False):
    """A server on 127.0.0.1:port; with fallback, a busy port moves on to the next ones, then to any free one."""
    ports = [port, *range(port + 1, port + 1 + FALLBACK_PORTS), 0] if fallback and port else [port]
    for i, p in enumerate(ports):
        try:
            return ThreadingHTTPServer(("127.0.0.1", p), make_handler)
        except OSError as e:
            if e.errno != errno.EADDRINUSE or i == len(ports) - 1:
                raise


def serve(md, options=None, port=0, fallback=False):
    """A server for the file, its first render done and its files watched; call serve_forever on it.

    With fallback, a busy port is not an error: the server takes the next free port instead.
    """
    md = Path(md).resolve()
    pages = Pages(md.parent, options or Options())
    server = bind(port, handler(pages, md), fallback)
    pages.get(md)
    threading.Thread(target=pages.watch, daemon=True).start()
    server.daemon_threads = True
    server.pages = pages
    return server


def open_browser(url):
    """Open the page with xdg-open; where there is none, as on a Mac, with Python's own webbrowser module."""
    try:
        subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        webbrowser.open(url)


def stop_when_deserted(server, grace=GRACE_S):
    """Shut the server down once a browser has come and every browser has been gone for the grace time."""

    def watch():
        while not server.pages.deserted(grace):
            time.sleep(POLL_S)
        server.shutdown()

    threading.Thread(target=watch, daemon=True).start()


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="mdpreview", description="A live preview of a markdown file, rendered by pandoc, reloaded on every save.")
    parser.add_argument("file", type=Path, help="the markdown file to preview")
    parser.add_argument("--port", type=int,
                        help=f"the port on 127.0.0.1 (default {DEFAULT_PORT}, or a free one if that is taken)")
    parser.add_argument("--open", action="store_true", help=argparse.SUPPRESS)  # the old flag: now the default
    parser.add_argument("--show-url", action="store_true", help="print the URL of the page on stdout")
    parser.add_argument("--keep-running", action="store_true",
                        help="keep serving after the last browser showing the page has closed")
    parser.add_argument("--from", dest="source_format", default="gfm",
                        help="pandoc's input format (default gfm)")
    parser.add_argument("--css", type=Path, help="a stylesheet in place of the default one")
    parser.add_argument("--lua-filter", type=Path, action="append",
                        help="a pandoc Lua filter; given once or more, it replaces the default link and math filters")
    parser.add_argument("--include-after-body", type=Path, action="append",
                        help="HTML added after the body; given once or more, it replaces the default math fitting "
                             "and contents highlighting")
    parser.add_argument("--no-toc", dest="toc", action="store_false", help="leave out the table of contents")
    parser.add_argument("--toc-depth", type=int, default=4,
                        help="the deepest heading level in the table of contents (default 4)")
    parser.add_argument("--no-files", dest="files", action="store_false",
                        help="leave out the column of links to the markdown files under the folder")
    parser.add_argument("--line-numbers", action="store_true",
                        help="show in the margin the line of the markdown file each block starts at")
    args = parser.parse_args(argv)

    if not args.file.is_file():
        sys.exit(f"mdpreview: no such file: {args.file}")
    options = Options(source_format=args.source_format, toc=args.toc, toc_depth=args.toc_depth,
                      files=args.files, line_numbers=args.line_numbers)
    if args.line_numbers and re.split(r"[+-]", args.source_format)[0] not in SOURCEPOS_FORMATS:
        sys.exit(f"mdpreview: --line-numbers needs one of the input formats {', '.join(SOURCEPOS_FORMATS)}: "
                 f"pandoc cannot tell the source lines of {args.source_format}")
    if args.css:
        options.css = args.css.resolve()
    if args.lua_filter:
        options.lua_filters = [p.resolve() for p in args.lua_filter]
    if args.include_after_body:
        options.after_body = [p.resolve() for p in args.include_after_body]
    missing = [p for p in options.assets() if not p.is_file()]
    if missing:
        sys.exit(f"mdpreview: no such file: {missing[0]}")

    port = DEFAULT_PORT if args.port is None else args.port
    try:
        server = serve(args.file, options, port, fallback=args.port is None)
    except OSError as e:
        sys.exit(f"mdpreview: cannot serve on port {port}: {e.strerror}")
    url = f"http://127.0.0.1:{server.server_address[1]}{server.pages.url(args.file.resolve())}"
    if args.show_url:
        print(url, flush=True)
    open_browser(url)
    if not args.keep_running:
        stop_when_deserted(server)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
