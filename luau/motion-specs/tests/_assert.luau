--!nonstrict
-- Minimal assertions for the Lune tests.
local A = {}

function A.eq(actual, expected, msg: string?)
	if actual ~= expected then
		error(string.format("%s: expected %s, got %s", msg or "eq", tostring(expected), tostring(actual)), 2)
	end
end

function A.near(actual, expected: number, tol: number, msg: string?)
	if type(actual) ~= "number" or math.abs(actual - expected) > tol then
		error(string.format("%s: expected %s +- %s, got %s", msg or "near", tostring(expected), tostring(tol), tostring(actual)), 2)
	end
end

function A.truthy(v, msg: string?)
	if not v then
		error((msg or "expected a true value") .. ", got " .. tostring(v), 2)
	end
end

function A.raises(fn, needle: string?, msg: string?)
	local ok, err = pcall(fn)
	if ok then
		error((msg or "expected an error") .. ": the call succeeded", 2)
	end
	if needle and not string.find(tostring(err), needle, 1, true) then
		error(string.format("%s: error %q does not mention %q", msg or "raises", tostring(err), needle), 2)
	end
end

function A.list(actual: { any }, expected: { any }, msg: string?)
	if #actual ~= #expected then
		error(string.format("%s: expected %d items, got %d", msg or "list", #expected, #actual), 2)
	end
	for i = 1, #expected do
		if actual[i] ~= expected[i] then
			error(string.format("%s: item %d: expected %s, got %s", msg or "list", i, tostring(expected[i]), tostring(actual[i])), 2)
		end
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
