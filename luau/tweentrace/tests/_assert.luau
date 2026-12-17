--!nonstrict
local A = {}

function A.eq(actual, expected, msg: string?)
	if actual ~= expected then
		error(string.format("%s: expected %s, got %s", msg or "eq", tostring(expected), tostring(actual)), 2)
	end
end

function A.truthy(v, msg: string?)
	if not v then
		error((msg or "expected truthy") .. ", got " .. tostring(v), 2)
	end
end

function A.near(actual: number, expected: number, tol: number, msg: string?)
	if type(actual) ~= "number" or math.abs(actual - expected) > tol then
		error(string.format("%s: expected %s +- %s, got %s", msg or "near", tostring(expected), tostring(tol), tostring(actual)), 2)
	end
end

-- Calls fn, requires an error whose message contains `needle`.
function A.raises(fn, needle: string?, msg: string?)
	local ok, err = pcall(fn)
	if ok then
		error((msg or "expected an error") .. ": call succeeded", 2)
	end
	if needle and not string.find(tostring(err), needle, 1, true) then
		error(string.format("%s: error %q does not mention %q", msg or "raises", tostring(err), needle), 2)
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
