--!strict
-- Test runner: lune run lune/roblox-inspector/tests/run_all.luau [name-filter]
-- Set TIG_LUNE to the lune executable if it is not on PATH.

local process = require("@lune/process")
local stdio = require("@lune/stdio")

local FILES = {
	"./test_bounds",
	"./test_assets",
	"./test_gui",
	"./test_stats_scripts",
	"./test_errors_json",
	"./test_adversarial",
	"./test_review_fixes",
}

local filter = process.args[1]
local passed, failed, skipped = 0, 0, 0
local failures = {}
local clock = os.clock
for _, f in FILES do
	local suite = (require :: any)(f)
	local names = {}
	for n in suite do
		table.insert(names, n)
	end
	table.sort(names)
	for _, n in names do
		if filter == nil or string.find(n, filter, 1, true) then
			local t0 = clock()
			local ok, err = pcall(suite[n])
			local dt = clock() - t0
			if ok and type(err) == "string" and string.sub(err, 1, 8) == "SKIPPED:" then
				skipped += 1
				stdio.write(string.format("SKIP %-48s %6.2fs\n     %s\n", n, dt, err))
			elseif ok then
				passed += 1
				stdio.write(string.format("PASS %-48s %6.2fs\n", n, dt))
			else
				failed += 1
				table.insert(failures, n)
				stdio.write(string.format("FAIL %-48s %6.2fs\n     %s\n", n, dt, tostring(err)))
			end
		end
	end
end
stdio.write(string.format("\n%d passed, %d failed, %d skipped\n", passed, failed, skipped))
if failed > 0 then
	stdio.write("failed: " .. table.concat(failures, ", ") .. "\n")
	process.exit(1)
end
process.exit(0)
