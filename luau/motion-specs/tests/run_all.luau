--!nonstrict
-- Runs every Lune test module. Usage (from luau/motion-specs): lune run tests/run_all.luau
local process = require("@lune/process")

local modules = {
	{ "test_motion", require("./test_motion") },
}

local passed, failed = 0, 0
for _, m in modules do
	local names = {}
	for name in m[2] do
		table.insert(names, name)
	end
	table.sort(names)
	for _, name in names do
		local ok, err = pcall(m[2][name])
		if ok then
			passed += 1
			print(string.format("PASSED %s.%s", m[1], name))
		else
			failed += 1
			print(string.format("FAILED %s.%s: %s", m[1], name, tostring(err)))
		end
	end
end
print(string.format("%d passed, %d failed", passed, failed))
process.exit(if failed == 0 then 0 else 1)
