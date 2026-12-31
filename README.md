# mdpreview

A live preview of a markdown file in your browser, rendered by [pandoc](https://pandoc.org), with math. Every
time you save the file, the page reloads and keeps its scroll position.

It exists for documents heavy with LaTeX math, where most markdown previewers fall short: pandoc parses the
math and writes it as MathML, which the browser typesets itself. The formulas are part of the page's text, so
the browser's find-in-page works as usual, and nothing is fetched from the internet.

## Requirements

- Python 3.11 or later. mdpreview uses only the standard library.
- `pandoc` on your PATH.
- A browser that renders MathML: Chrome or Edge 109 or later, Firefox, Safari. A math font such as Latin Modern
  Math or STIX Two Math makes the formulas look their best.

## Install

mdpreview does the rendering with pandoc, so install `pandoc` first and make sure it is on your PATH:

```sh
sudo apt install pandoc      # Debian, Ubuntu
sudo dnf install pandoc      # Fedora
brew install pandoc          # macOS
```

For other systems, see [pandoc's installation page](https://pandoc.org/installing.html).

Then install mdpreview from GitHub:

```sh
uv tool install git+https://github.com/bvdeenen/mdpreview
# or: pipx install git+https://github.com/bvdeenen/mdpreview
```

From a local checkout, `uv tool install .` does the same.

## Run

```sh
mdpreview notes.md
```

Without installing it, from a checkout:

```sh
uv run --project path/to/mdpreview mdpreview notes.md
python -m mdpreview notes.md   # with src/ on PYTHONPATH
```

The page is served at `http://127.0.0.1:8060/notes.html`, and opened in your default browser. If port 8060
is taken, mdpreview takes the next free one; the browser opens on that one, and `--show-url` prints its URL. Ctrl+C stops the server.

Once a browser has opened the page, the server also stops by itself a few seconds after the last browser tab
showing it has closed. A reload or a link to another page reconnects well within that time. Pass `--keep-running`
to keep it serving.

## What it does

- **Renders** the file with `pandoc -f gfm -t html5 -s --mathml --toc` to stdout. Nothing is written beside the file.
- **Watches** the file every quarter second. It also watches every `.md` page under the file's folder that you open through a link,
  and the stylesheet, Lua filters and included HTML. A changed page is rendered again at once.
- **Reloads** through a server-sent event. Each page listens for its own changes; a change to the stylesheet, a
  filter or an include reloads every page. The page comes back to where you were reading once it has loaded.
- **Follows links** between pages. The default Lua filter turns `other.md#part` into `other.html#part`, and
  `vectors/README.md` into `vectors/README.html`; the server renders these on demand. A request for a `.md` file
  itself, as from a link in raw HTML, is redirected to its rendered page.
- **Rewrites math commands** that pandoc cannot convert to MathML, such as `\Bigl` and `\rlap`, to ones it can.
  A formula pandoc still cannot convert is shown as its TeX source.
- **Shows pandoc's errors** in the page itself, and prints them on stderr. The next good render replaces them.
- **Shows a table of contents** of the headings: a sidebar on a wide window, a box above the text on a narrow
  one. The section you are reading is marked in it.
- **Lists the markdown files** under the file's folder in a column of links on the left, with the open page
  marked. A file is shown by its first level 1 heading, with its name as the tooltip, or by its name when it
  has no such heading. Hidden folders (`.git`, `.venv`), dependency folders (`node_modules`, `vendor`, `site-packages`,
  `__pycache__`) and any folder holding a Python or conda environment are left out. A file added or removed, or
  a title changed, reloads the pages. On a very wide window it sits left of the table of contents; on a narrower one it is a
  short scrolling box above the text.
- **Shows source line numbers**, with `--line-numbers`: the line of the markdown file each heading, paragraph,
  list item, code block and table starts at, in the left margin. That lets you point someone else, or an AI
  reading the markdown, at a place in a long document. A paragraph or a code block of several lines has the
  number of its first line.
- **Fits wide equations**: a display equation wider than the column is scaled down to fit.
- **Stays local**: it listens on 127.0.0.1 only, and serves only files under the previewed file's folder.

## Options

| option | default | what it does |
| -- | -- | -- |
| `--port N` | 8060, or the next free port | the port on 127.0.0.1; a port given here must be free |
| `--keep-running` | | keeps serving after the last browser tab has closed |
| `--show-url` | | prints the URL of the page on stdout |
| `--from FORMAT` | `gfm` | pandoc's input format, for example `markdown` or `commonmark_x` |
| `--no-toc` | | leaves out the table of contents |
| `--no-files` | | leaves out the column of markdown files |
| `--toc-depth N` | 4 | the deepest heading level in the table of contents |
| `--line-numbers` | | shows the markdown file's line numbers in the margin; needs the input format `gfm`, `commonmark` or `commonmark_x` |
| `--css FILE` | a screen stylesheet, light or dark | your own stylesheet in its place |
| `--lua-filter FILE` | the link and math filters | a pandoc Lua filter; given once or more, it replaces the default |
| `--include-after-body FILE` | the equation fitting, the contents marking | HTML after the body; given once or more, it replaces the default |

To keep the defaults beside your own filter or include, pass the default's file as well: they are in
`src/mdpreview/assets/`.

## Development

```sh
uv run pytest
```

The tests start the server on a free port, and are skipped where pandoc is missing.

## License

MIT, see [LICENSE](LICENSE).
