-- A relative link to a markdown file goes to its rendered page: notes.md#part becomes notes.html#part, and
-- vectors/README.md becomes vectors/README.html. Links with a scheme (https:, mailto:) are left alone.
function Link(el)
  local t = el.target
  if t:match("^%a[%w+.-]*:") or t:match("^//") then
    return el
  end
  local path, rest = t:match("^([^#?]*)(.*)$")
  if path:match("%.md$") then
    el.target = path:sub(1, -4) .. ".html" .. rest
  end
  return el
end
