--!strict
-- A strict JSON decoder for tests. Unlike serde.decode, it keeps JSON null
-- as the sentinel jsonstrict.NULL, so a test can tell "key present with
-- null" from "key missing". It rejects trailing data and invalid syntax.

local jsonstrict = {}

jsonstrict.NULL = setmetatable({}, { __tostring = function()
	return "NULL"
end })
local ARRAY = { __array = true }

function jsonstrict.isArray(t: any): boolean
	return type(t) == "table" and getmetatable(t) == ARRAY
end

function jsonstrict.decode(s: string): any
	local i = 1
	local n = #s
	local function fail(msg: string): never
		error(string.format("json: %s at byte %d", msg, i), 0)
	end
	local function ws()
		local _, e = string.find(s, "^[ \t\r\n]*", i)
		i = (e :: number) + 1
	end
	local value: () -> any
	local function str(): string
		i += 1 -- opening quote
		local out = {}
		while true do
			if i > n then
				fail("unterminated string")
			end
			local c = string.sub(s, i, i)
			if c == '"' then
				i += 1
				break
			elseif c == "\\" then
				local e = string.sub(s, i + 1, i + 1)
				local map = { ['"'] = '"', ["\\"] = "\\", ["/"] = "/", b = "\b", f = "\f", n = "\n", r = "\r", t = "\t" }
				if map[e] then
					table.insert(out, map[e])
					i += 2
				elseif e == "u" then
					local hex = string.sub(s, i + 2, i + 5)
					if not string.match(hex, "^%x%x%x%x$") then
						fail("bad \\u escape")
					end
					local cp = tonumber(hex, 16) :: number
					i += 6
					if cp >= 0xD800 and cp <= 0xDBFF and string.sub(s, i, i + 1) == "\\u" then
						local lo = tonumber(string.sub(s, i + 2, i + 5), 16) :: number
						cp = 0x10000 + (cp - 0xD800) * 0x400 + (lo - 0xDC00)
						i += 6
					end
					table.insert(out, utf8.char(cp))
				else
					fail("bad escape")
				end
			elseif string.byte(c) < 32 then
				fail("raw control character in string")
			else
				local j = string.find(s, '["\\%c]', i) or (n + 1)
				table.insert(out, string.sub(s, i, j - 1))
				i = j
			end
		end
		return table.concat(out)
	end
	function value(): any
		ws()
		local c = string.sub(s, i, i)
		if c == "{" then
			i += 1
			local obj = {}
			ws()
			if string.sub(s, i, i) == "}" then
				i += 1
				return obj
			end
			while true do
				ws()
				if string.sub(s, i, i) ~= '"' then
					fail("expected key")
				end
				local k = str()
				if obj[k] ~= nil then
					fail("duplicate key " .. k)
				end
				ws()
				if string.sub(s, i, i) ~= ":" then
					fail("expected ':'")
				end
				i += 1
				obj[k] = value()
				ws()
				local d = string.sub(s, i, i)
				i += 1
				if d == "}" then
					return obj
				elseif d ~= "," then
					fail("expected ',' or '}'")
				end
			end
		elseif c == "[" then
			i += 1
			local arr = setmetatable({}, ARRAY)
			ws()
			if string.sub(s, i, i) == "]" then
				i += 1
				return arr
			end
			while true do
				table.insert(arr, value())
				ws()
				local d = string.sub(s, i, i)
				i += 1
				if d == "]" then
					return arr
				elseif d ~= "," then
					fail("expected ',' or ']'")
				end
			end
		elseif c == '"' then
			return str()
		elseif string.sub(s, i, i + 3) == "null" then
			i += 4
			return jsonstrict.NULL
		elseif string.sub(s, i, i + 3) == "true" then
			i += 4
			return true
		elseif string.sub(s, i, i + 4) == "false" then
			i += 5
			return false
		else
			local num = string.match(s, "^-?%d+%.?%d*[eE]?[-+]?%d*", i)
			if not num or num == "" or num == "-" then
				fail("unexpected character '" .. c .. "'")
			end
			i += #(num :: string)
			return tonumber(num)
		end
	end
	local v = value()
	ws()
	if i <= n then
		fail("trailing data")
	end
	return v
end

return jsonstrict
