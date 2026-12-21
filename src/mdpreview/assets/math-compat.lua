-- pandoc converts the TeX math to MathML itself, and does not know every command MathJax does. A formula it cannot
-- convert is shown as its TeX source, so the commands below are rewritten to ones it knows before it converts.
local renamed = {
  Bigl = "Big", Bigr = "Big",  -- \bigl, \biggl and \Biggl are known, \Bigl is not
  bigm = "big", Bigm = "Big", biggm = "bigg", Biggm = "Bigg",
}
-- overlap and height tricks have no MathML counterpart here: their argument is kept, as a plain group
local dropped = { "rlap", "llap", "clap", "mathrlap", "mathllap", "mathclap", "smash" }

function Math(el)
  local t = el.text
  for from, to in pairs(renamed) do
    t = t:gsub("\\" .. from .. "%f[%A]", "\\" .. to)
  end
  for _, name in ipairs(dropped) do
    t = t:gsub("\\" .. name .. "%f[%A]", "")
  end
  el.text = t
  return el
end
