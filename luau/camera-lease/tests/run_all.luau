--!nonstrict
-- Runs every offline test module. Usage (from luau/camera-lease):
--   lune run tests/run_all.luau            (set TIG_LUNE for the place-builder tests)
--   lune run tests/run_all.luau <filter>   (only tests whose name contains <filter>)
local process = require("@lune/process")

local filter = process.args[1]

local modules = {
	{ "test_required", require("./test_required") },
	{ "test_adversarial", require("./test_adversarial") },
	{ "test_review_fixes", require("./test_review_fixes") },
	{ "test_runner_core", require("./test_runner_core") },
	{ "test_place", require("./test_place") },
	{ "test_respawn_measured", require("./test_respawn_measured") },
}

local passed, failed, skipped = 0, 0, 0
for _, m in modules do
	local names = {}
	for name in m[2] do
		table.insert(names, name)
	end
	table.sort(names)
	for _, name in names do
		if filter == nil or string.find(name, filter, 1, true) then
			local ok, err = pcall(m[2][name])
			if ok then
				passed += 1
				print(string.format("PASSED %s.%s", m[1], name))
			elseif type(err) == "table" and type(err.skip) == "string" then
				-- a test that cannot run here (A.skip): counted and named, never a pass or a failure
				skipped += 1
				print(string.format("SKIPPED %s.%s: %s", m[1], name, err.skip))
			else
				failed += 1
				print(string.format("FAILED %s.%s: %s", m[1], name, tostring(err)))
			end
		end
	end
end
print(string.format("%d passed, %d failed, %d skipped", passed, failed, skipped))
process.exit(if failed == 0 then 0 else 1)
