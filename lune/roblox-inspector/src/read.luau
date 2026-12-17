--!strict
-- Guarded property reads (spec section 3, "Robust reads").

local read = {}

-- First line of an error message, without Lune's stack dump.
function read.reason(err: any): string
	local s = tostring(err)
	s = string.gsub(s, "^%s*<?LuaError%(%s*", "")
	s = string.gsub(s, "%s*%[Stack Begin%].*$", "")
	s = string.gsub(s, "%)>%s*$", "")
	local first = string.match(s, "^[^\r\n]*") or s
	first = string.gsub(first, "^%s+", "")
	first = string.gsub(first, "%s+$", "")
	return first
end

-- Read inst[prop] under pcall. On failure, records UNSET_PROPERTY (severity
-- info: "missing default value", the property is simply not stored) or
-- PROPERTY_READ_FAILED (any other error), grouped by class, property and
-- reason, and returns nil, false. Never raises.
function read.prop(inst: any, prop: string, warn: any, path: string): (any, boolean)
	local ok, v = pcall(function()
		return inst[prop]
	end)
	if ok then
		return v, true
	end
	local cls = "?"
	pcall(function()
		cls = inst.ClassName
	end)
	local why = read.reason(v)
	if string.find(why, "missing default value", 1, true) then
		-- The property is not stored in the file and Lune has no default for
		-- it (for example a ContentId property migrated to Content on load).
		warn:add(
			"UNSET_PROPERTY",
			string.format("%s.%s has no stored value (%s)", cls, prop, why),
			path,
			{ class = cls, property = prop }
		)
	else
		warn:add(
			"PROPERTY_READ_FAILED",
			string.format("cannot read %s.%s: %s", cls, prop, why),
			path,
			{ class = cls, property = prop }
		)
	end
	return nil, false
end

return read
