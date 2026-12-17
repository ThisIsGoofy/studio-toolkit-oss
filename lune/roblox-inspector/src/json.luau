--!strict
-- Minimal JSON encoder with full float precision (CONTRACTS C-T5),
-- NaN/Inf -> null, explicit nulls (json.null), explicit empty arrays,
-- sorted object keys, and
-- invalid UTF-8 replaced by U+FFFD (CONTRACTS section 4).

local json = {}

local ARRAY_MT = { __jsontype = "array" }

-- Explicit JSON null. Luau tables cannot hold nil values, so every
-- documented field that may be "no value" is set to json.null instead.
json.null = setmetatable({}, { __jsontype = "null", __tostring = function()
	return "null"
end }) :: any

-- nil -> json.null; anything else unchanged.
function json.N(v: any): any
	if v == nil then
		return json.null
	end
	return v
end

-- Marks a table as a JSON array (needed for empty arrays).
function json.array(t: { any }?): { any }
	return setmetatable(t or {}, ARRAY_MT) :: any
end

local ESC: { [string]: string } = {
	['"'] = '\\"',
	["\\"] = "\\\\",
	["\b"] = "\\b",
	["\f"] = "\\f",
	["\n"] = "\\n",
	["\r"] = "\\r",
	["\t"] = "\\t",
}

local function fixUtf8(s: string): string
	if utf8.len(s) then
		return s
	end
	local out = {}
	local i = 1
	local n = #s
	while i <= n do
		local len, bad = utf8.len(s, i)
		if len then
			table.insert(out, string.sub(s, i))
			break
		end
		local badPos = bad :: number
		table.insert(out, string.sub(s, i, badPos - 1))
		table.insert(out, "\u{FFFD}")
		i = badPos + 1
	end
	return table.concat(out)
end
json.fixUtf8 = fixUtf8

local function encodeString(s: string): string
	s = fixUtf8(s)
	s = string.gsub(s, '[%c"\\]', function(c: string): string
		local e = ESC[c]
		if e then
			return e
		end
		return string.format("\\u%04x", string.byte(c))
	end)
	return '"' .. s .. '"'
end
json.encodeString = encodeString

local function encodeNumber(x: number): string
	if x ~= x or x == math.huge or x == -math.huge then
		return "null"
	end
	if x == math.floor(x) and math.abs(x) < 2 ^ 53 then
		if x == 0 then
			return "0"
		end
		return string.format("%d", x)
	end
	for _, fmt in { "%.15g", "%.16g" } do
		local s = string.format(fmt, x)
		if tonumber(s) == x then
			return s
		end
	end
	return string.format("%.17g", x)
end
json.encodeNumber = encodeNumber

local function isArray(t: { [any]: any }): boolean
	local mt = getmetatable(t :: any)
	if mt == ARRAY_MT then
		return true
	end
	if next(t) == nil then
		return false
	end
	return rawget(t, 1) ~= nil
end

local function encodeValue(v: any, buf: { string }, stackDepth: number)
	local tv = type(v)
	if v == nil or v == json.null then
		table.insert(buf, "null")
	elseif tv == "boolean" then
		table.insert(buf, if v then "true" else "false")
	elseif tv == "number" then
		table.insert(buf, encodeNumber(v))
	elseif tv == "string" then
		table.insert(buf, encodeString(v))
	elseif tv == "table" then
		if stackDepth > 200 then
			error("json: nesting deeper than 200")
		end
		if isArray(v) then
			table.insert(buf, "[")
			local n = #v
			for i = 1, n do
				if i > 1 then
					table.insert(buf, ",")
				end
				encodeValue(v[i], buf, stackDepth + 1)
			end
			table.insert(buf, "]")
		else
			local keys = {}
			for k in v do
				if type(k) ~= "string" then
					error("json: object key is not a string: " .. tostring(k))
				end
				table.insert(keys, k)
			end
			table.sort(keys)
			table.insert(buf, "{")
			for i, k in keys do
				if i > 1 then
					table.insert(buf, ",")
				end
				table.insert(buf, encodeString(k))
				table.insert(buf, ":")
				encodeValue(v[k], buf, stackDepth + 1)
			end
			table.insert(buf, "}")
		end
	else
		-- Roblox datatypes or other userdata: never silently dropped.
		table.insert(buf, encodeString(tostring(v)))
	end
end

function json.encode(v: any): string
	local buf = {}
	encodeValue(v, buf, 0)
	return table.concat(buf)
end

return json
