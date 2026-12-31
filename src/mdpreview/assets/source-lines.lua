-- With pandoc's sourcepos extension every element carries its place in the markdown file, as
-- data-pos="notes.md@12:1-14:1", and every word is wrapped in a span of its own. This filter keeps one thing of
-- that: the line a block starts at, as data-line="12", which the stylesheet shows in the margin. The spans around
-- the words are taken away again, so the page is otherwise the one rendered without the extension.

-- the first line of "notes.md@12:1-14:1"; a table has two ranges, "notes.md@18:1-19:1;17:1-20:1"
local function first_line(pos)
  local first
  for line in pos:gsub("^.*@", ""):gmatch("(%d+):%d+%-%d+:%d+") do
    line = tonumber(line)
    if not first or line < first then
      first = line
    end
  end
  return first
end

local function forget(el)
  local pos = el.attributes["data-pos"]
  el.attributes["data-pos"] = nil
  el.attributes["wrapper"] = nil
  return pos
end

local function inline(el)
  forget(el)
  return el
end

local function block(el)
  local pos = forget(el)
  local line = pos and first_line(pos)
  if line then
    el.attributes["data-line"] = tostring(line)
  end
  return el
end

-- a list or a quote is numbered by what is in it, not as a whole as well
local containers = { BulletList = true, OrderedList = true, DefinitionList = true, BlockQuote = true }

function Span(el)
  if el.attributes["wrapper"] then
    return el.content
  end
  return inline(el)
end

function Div(el)
  if el.attributes["wrapper"] and #el.content == 1 and containers[el.content[1].t] then
    return el.content
  end
  return block(el)
end

-- a table cannot hold the number itself: the browser would put it beside the second row
function Table(el)
  local pos = forget(el)
  local line = pos and first_line(pos)
  if not line then
    return el
  end
  return pandoc.Div({ el }, pandoc.Attr("", {}, { { "data-line", tostring(line) } }))
end

-- pandoc reads a ```math block as a display formula, but not once the block carries its source position: with
-- the extension it stays a code block, so it is made the formula here
function CodeBlock(el)
  if #el.classes == 1 and el.classes[1] == "math" then
    local line = first_line(forget(el) or "")
    local formula = pandoc.Para({ pandoc.Math("DisplayMath", el.text) })
    if not line then
      return formula
    end
    return pandoc.Div({ formula }, pandoc.Attr("", {}, { { "data-line", tostring(line) } }))
  end
  return block(el)
end

Link, Image, Code = inline, inline, inline
Header, Figure = block, block
