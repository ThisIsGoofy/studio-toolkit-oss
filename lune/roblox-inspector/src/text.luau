--!strict
-- Human text output: control characters in names must not reach a terminal
-- raw (a name with a newline could forge lines; ESC could move the cursor).

local json = require("./json")

local text = {}

-- Escapes C0 controls (including tab and newline), DEL and C1 controls
-- (U+0080..U+009F) as \xNN / \u{NNNN}; invalid UTF-8 becomes U+FFFD.
function text.clean(s: string): string
	s = json.fixUtf8(s)
	s = string.gsub(s, "[%z\1-\31\127]", function(c: string): string
		return string.format("\\x%02X", string.byte(c))
	end)
	s = string.gsub(s, "\194([\128-\159])", function(c: string): string
		return string.format("\\u{%04X}", string.byte(c))
	end)
	return s
end

return text
