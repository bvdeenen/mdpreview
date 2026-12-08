-- A link to a sibling markdown file goes to its rendered page: notes.md#part becomes notes.html#part.
function Link(el)
  el.target = el.target:gsub("^([^/:#]+)%.md(#?)", "%1.html%2")
  return el
end
