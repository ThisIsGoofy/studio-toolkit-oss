--!nonstrict
-- Minimal assertions for the offline tests.
local A = {}

local function show(v): string
	if type(v) == "table" and v.Name then
		return "<" .. tostring(v.ClassName) .. " " .. tostring(v.Name) .. ">"
	elseif type(v) == "table" and v.tag then
		return "<cframe " .. tostring(v.tag) .. ">"
	end
	return tostring(v)
end
A.show = show

function A.eq(actual, expected, msg: string?)
	if actual ~= expected then
		error(string.format("%s: expected %s, got %s", msg or "eq", show(expected), show(actual)), 2)
	end
end

function A.truthy(v, msg: string?)
	if not v then
		error((msg or "expected truthy") .. ", got " .. show(v), 2)
	end
end

function A.falsy(v, msg: string?)
	if v then
		error((msg or "expected falsy") .. ", got " .. show(v), 2)
	end
end

-- Compares the camera state table {type, subject, fov, cframe?} field by field.
function A.state(actual, expected, msg: string?, withCFrame: boolean?)
	local fields = { "type", "subject", "fov" }
	if withCFrame then
		table.insert(fields, "cframe")
	end
	for _, f in fields do
		if actual[f] ~= expected[f] then
			error(string.format("%s: camera %s expected %s, got %s", msg or "state", f, show(expected[f]), show(actual[f])), 2)
		end
	end
end

function A.list(actual, expected, msg: string?)
	local a = table.concat(actual, ",")
	local e = table.concat(expected, ",")
	if a ~= e then
		error(string.format("%s: expected [%s], got [%s]", msg or "list", e, a), 2)
	end
end

-- A test that cannot run here (a missing tool) calls A.skip(reason): the runner counts it as
-- skipped and prints the reason; it is never a pass and never a failure.
function A.skip(reason: string)
	error(setmetatable({ skip = reason }, {
		__tostring = function(s)
			return "SKIPPED: " .. s.skip
		end,
	}), 0)
end

function A.isSkip(err): boolean
	return type(err) == "table" and type(err.skip) == "string"
end

return A
