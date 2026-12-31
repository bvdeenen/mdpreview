"""The render and the server: a page with math and the reload hook, siblings by link, nothing outside the folder,
and a reload told to the browsers of the page that changed alone."""

import shutil
import threading
import time
import urllib.error
import urllib.request

import pytest

from mdpreview.server import OWN, Options, first_title, main, markdown_files, serve, stop_when_deserted

pytestmark = pytest.mark.skipif(shutil.which("pandoc") is None, reason="pandoc is not on the PATH")


@pytest.fixture
def site(tmp_path):
    (tmp_path / "main.md").write_text("# Main\n\nInline $E = mc^2$, and see [the other](other.md#part).\n")
    (tmp_path / "other.md").write_text("# Other\n\n## Part\n")
    (tmp_path / "vectors").mkdir()
    (tmp_path / "vectors" / "README.md").write_text("# Vectors\n\nBack to [main](../main.md).\n")
    (tmp_path / "picture.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    server = serve(tmp_path / "main.md")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield tmp_path, f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def get(url):
    with urllib.request.urlopen(url, timeout=5) as r:
        return r.status, r.headers.get("Content-Type"), r.read().decode()


def test_the_page_has_its_math_its_style_its_link_and_the_hook(site):
    _, base = site
    status, kind, page = get(base + "/")  # redirected to /main.html
    assert status == 200 and kind.startswith("text/html")
    assert '<math display="inline"' in page and "mathjax" not in page.lower()
    assert f'href="{OWN}style.css"' in page and 'href="other.html#part"' in page
    assert "EventSource" in page and page.index("EventSource") < page.index("</body>")
    assert get(base + OWN + "style.css")[1].startswith("text/css")


def test_math_commands_pandoc_does_not_know_are_rewritten(tmp_path):
    (tmp_path / "main.md").write_text("$\\max\\Bigl(a \\bigm| b,\\; \\rlap{c}\\Bigr)$ and $$\\smash{x}$$\n")
    server = serve(tmp_path / "main.md")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    page = get(f"http://127.0.0.1:{server.server_address[1]}/main.html")[2]
    server.shutdown()
    assert page.count("<math ") == 2 and 'class="math' not in page


def test_a_sibling_page_and_a_file_beside_it_are_served(site):
    _, base = site
    assert "<h2 id=\"part\">Part</h2>" in get(base + "/other.html")[2]
    assert get(base + "/picture.svg")[1] == "image/svg+xml"


def test_a_page_in_a_subfolder_is_linked_and_served(tmp_path):
    (tmp_path / "main.md").write_text("[v](vectors/README.md#top) [w](https://example.com/x.md) [u](./u.md?a=1)\n")
    server = serve(tmp_path / "main.md")
    try:
        page = server.pages.get(tmp_path / "main.md")
    finally:
        server.server_close()
    assert 'href="vectors/README.html#top"' in page
    assert 'href="https://example.com/x.md"' in page and 'href="./u.html?a=1"' in page


def test_a_markdown_file_is_redirected_to_its_page(site):
    _, base = site
    status, kind, page = get(base + "/vectors/README.md")
    assert status == 200 and kind.startswith("text/html")
    assert "<h1" in page and 'href="../main.html"' in page


def test_nothing_outside_the_folder_is_served(site):
    _, base = site
    for path in ("/../secret.md", "/%2e%2e/secret.html", "/missing.html"):
        with pytest.raises(urllib.error.HTTPError) as e:
            get(base + path)
        assert e.value.code == 404


def test_a_change_reloads_the_browsers_of_that_page_alone(site):
    folder, base = site
    get(base + "/other.html")  # watched from here on
    heard = {}

    def listen(page):
        with urllib.request.urlopen(f"{base}{OWN}events?page=/{page}", timeout=5) as r:
            r.readline(), r.readline()  # ": connected"
            try:
                heard[page] = r.readline().decode().strip()
            except TimeoutError:
                heard[page] = None

    threads = [threading.Thread(target=listen, args=(p,)) for p in ("main.html", "other.html")]
    for t in threads:
        t.start()
    time.sleep(0.5)
    (folder / "main.md").write_text("# Main\n\nMain, edited\n")  # the title is kept: a new one reloads every page
    for t in threads:
        t.join()
    assert heard == {"main.html": "event: reload", "other.html": None}
    assert "Main, edited" in get(base + "/main.html")[2]


def test_a_pandoc_error_is_shown_in_the_page_and_on_stderr(tmp_path, capsys):
    (tmp_path / "main.md").write_text("# Main\n")
    server = serve(tmp_path / "main.md", Options(source_format="no-such-format"))
    page = server.pages.get(tmp_path / "main.md")
    server.server_close()
    assert "pandoc failed" in page and "EventSource" in page
    out, err = capsys.readouterr()
    assert out == "" and "pandoc failed on main.md" in err and "Unknown input format" in err


def test_the_server_stops_once_the_browser_has_gone(tmp_path):
    (tmp_path / "main.md").write_text("# Main\n")
    server = serve(tmp_path / "main.md")
    stop_when_deserted(server, grace=0.5)
    running = threading.Thread(target=server.serve_forever, daemon=True)
    running.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    time.sleep(1)
    assert running.is_alive()  # no browser has come yet
    with urllib.request.urlopen(f"{base}{OWN}events?page=/main.html", timeout=5) as r:
        r.readline()
        time.sleep(1)
        assert running.is_alive()  # a browser is listening
    running.join(timeout=5)  # the browser closed
    server.server_close()
    assert not running.is_alive()


def test_the_page_has_a_table_of_contents(site):
    _, base = site
    page = get(base + "/other.html")[2]
    assert '<nav id="TOC"' in page and 'href="#part"' in page


def test_the_table_of_contents_can_be_left_out(tmp_path):
    (tmp_path / "main.md").write_text("# Main\n\n## Part\n")
    server = serve(tmp_path / "main.md", Options(toc=False))
    try:
        assert 'id="TOC"' not in server.pages.get(tmp_path / "main.md")
    finally:
        server.server_close()


def test_the_markdown_files_are_listed_but_not_those_in_dependencies(tmp_path):
    for p in ("b.md", "a.md", "notes.txt", "docs/z.md", "docs/deep/y.md", "node_modules/pkg/README.md",
              ".venv/lib/x.md", "env/pyvenv.cfg", "env/lib/x.md", ".git/x.md", "vendor/v.md"):
        (tmp_path / p).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / p).write_text("# x\n")
    assert markdown_files(tmp_path) == ["a.md", "b.md", "docs/z.md", "docs/deep/y.md"]


def test_the_page_has_a_column_of_files_with_its_own_marked(site):
    _, base = site
    page = get(base + "/vectors/README.html")[2]
    nav = page[page.index('<nav id="mdfiles"'):]
    nav = nav[:nav.index("</nav>")]
    assert page.index('id="mdfiles"') < page.index("<h1")
    assert 'href="/main.html"' in nav and 'href="/other.html"' in nav
    assert '<a href="/vectors/README.html" class="active"' in nav


@pytest.mark.parametrize("text, title", [
    ("# Plain\n", "Plain"),
    ("intro\n\n## Sub\n\n# The `code` and **bold** [link](x.md) #\n# Second\n", "The code and bold link"),
    ("Underlined\n==========\n", "Underlined"),
    ("```sh\n# a comment\n```\n\n# Real\n", "Real"),
    ("#hashtag\n\n## Only a second level\n", None),
    ("", None),
])
def test_the_first_level_1_heading_is_the_title(tmp_path, text, title):
    (tmp_path / "a.md").write_text(text)
    assert first_title(tmp_path / "a.md") == title


def test_the_file_column_shows_titles_and_names_where_there_is_none(site):
    folder, base = site
    (folder / "untitled.md").write_text("no heading\n")
    time.sleep(2.5)  # the next search of the folder
    page = get(base + "/main.html")[2]
    assert '<a href="/other.html" title="other.md">Other</a>' in page
    assert '<a href="/vectors/README.html" title="README.md">Vectors</a>' in page
    assert '<a href="/untitled.html">untitled.md</a>' in page


def test_a_changed_title_reloads_every_page(site):
    folder, base = site
    get(base + "/main.html")
    heard = {}

    def listen():
        with urllib.request.urlopen(f"{base}{OWN}events?page=/main.html", timeout=5) as r:
            r.readline(), r.readline()  # ": connected"
            heard["line"] = r.readline().decode().strip()

    stream = threading.Thread(target=listen, daemon=True)
    stream.start()
    time.sleep(0.3)
    (folder / "other.md").write_text("# Renamed\n")
    stream.join(timeout=5)
    assert heard.get("line") == "event: reload"
    assert ">Renamed</a>" in get(base + "/main.html")[2]


def test_a_new_file_reloads_every_page_and_is_listed(site):
    folder, base = site
    get(base + "/main.html")
    heard = {}

    def listen():
        with urllib.request.urlopen(f"{base}{OWN}events?page=/main.html", timeout=5) as r:
            r.readline(), r.readline()  # ": connected"
            heard["line"] = r.readline().decode().strip()

    stream = threading.Thread(target=listen, daemon=True)
    stream.start()
    time.sleep(0.3)
    (folder / "new.md").write_text("# New\n")
    stream.join(timeout=5)
    assert heard.get("line") == "event: reload"
    assert 'href="/new.html"' in get(base + "/main.html")[2]


def test_the_file_column_can_be_left_out(site):
    folder, _ = site
    server = serve(folder / "main.md", Options(files=False))
    try:
        assert 'id="mdfiles"' not in server.pages.with_files(server.pages.get(folder / "main.md"), folder / "main.md")
    finally:
        server.server_close()


@pytest.mark.parametrize("flags, shown", [([], False), (["--show-url"], True)])
def test_the_url_is_printed_only_when_asked(tmp_path, capsys, monkeypatch, flags, shown):
    from mdpreview import server

    (tmp_path / "main.md").write_text("# Main\n")
    monkeypatch.setattr(server, "open_browser", lambda url: None)
    monkeypatch.setattr(server.ThreadingHTTPServer, "serve_forever", lambda self: None)
    server.main([str(tmp_path / "main.md"), "--port", "0", "--keep-running", *flags])
    out = capsys.readouterr().out
    if shown:
        assert out.startswith("http://127.0.0.1:") and out.rstrip().endswith("/main.html")
    else:
        assert out == ""


def test_the_source_lines_are_marked_when_asked(tmp_path):
    text = "# Main\n\nSome $x^2$ text,\nsee [the other](other.md).\n\n- one\n- two\n\n| a |\n|---|\n| 1 |\n"
    text += "\n```math\n\\Bigl(a\\Bigr)\n```\n\n$$\nb\n$$\n"
    (tmp_path / "main.md").write_text(text)
    pages = {}
    for numbered in (False, True):
        server = serve(tmp_path / "main.md", Options(line_numbers=numbered))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        pages[numbered] = get(f"http://127.0.0.1:{server.server_address[1]}/main.html")[2]
        server.shutdown()
    page = pages[True]
    assert "data-line" not in pages[False]
    assert '<h1 data-line="1" id="main">Main</h1>' in page and '<div data-line="3">\n<p>Some\n<math' in page
    assert '<li><div data-line="6">\none\n</div></li>' in page and '<div data-line="7">' in page
    assert '<div data-line="9">\n<table>' in page and page.count('data-line="6"') == 1  # the list has no number
    assert page.count("<math ") == pages[False].count("<math ") == 3 and "<pre" not in page  # a ```math block too
    assert '<div data-line="13">\n<p><math display="block"' in page
    # nothing else of pandoc's source positions is left: no span around every word, and the link is still followed
    assert "data-pos" not in page and "data-wrapper" not in page and 'href="other.html"' in page


def test_line_numbers_need_an_input_format_with_source_positions(tmp_path):
    (tmp_path / "main.md").write_text("# Main\n")
    with pytest.raises(SystemExit, match="--line-numbers needs one of the input formats"):
        main([str(tmp_path / "main.md"), "--line-numbers", "--from", "markdown"])
