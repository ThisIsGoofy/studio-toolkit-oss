--!strict
local roblox = require("@lune/roblox")
local serde = require("@lune/serde")
local lib = require("./lib")
local paths = require("../src/paths")
local json = require("../src/json")

local R = "tig.inspect-result/v0"

local tests = {}

tests.adversarial_deep_hierarchy = function()
	local DEPTH = 3000
	local root = roblox.Instance.new("Folder")
	root.Name = "L0"
	local cur = root
	for i = 1, DEPTH do
		local f = roblox.Instance.new(if i % 2 == 0 then "Model" else "Folder")
		f.Name = "L" .. i
		f.Parent = cur
		cur = f
	end
	local p = lib.new("Part", cur, { Name = "Bottom", Size = roblox.Vector3.new(2, 2, 2), CFrame = roblox.CFrame.new(5, 5, 5) })
	local okSer, err = pcall(function()
		lib.writeModel(lib.gen("deep.rbxm"), { root })
	end)
	if not okSer then
		-- The serializer itself cannot write this depth; record it in the failure.
		error("Lune could not serialize a " .. DEPTH .. "-deep model: " .. tostring(err))
	end
	local path = lib.gen("deep.rbxm")
	local r = lib.run({ "tree", path, "--json" })
	lib.eq(r.code, 0, "tree exit (stderr " .. string.sub(r.stderr, 1, 300) .. ")")
	lib.eq(#r.json.result.nodes, 7, "default max depth 6 gives 7 levels")
	lib.eq(r.json.result.nodes_with_children_beyond_max_depth, 1, "depth cut reported")
	local r2 = lib.run({ "tree", path, "--json", "--max-depth", "100000" })
	lib.eq(r2.code, 0, "unbounded tree exit")
	lib.eq(#r2.json.result.nodes, DEPTH + 2, "all levels listed")
	local r3 = lib.run({ "bounds", path, "--json" })
	lib.eq(r3.code, 0, "bounds exit")
	lib.boxNear(r3.json.result.bounds, { min = { 4, 4, 4 }, max = { 6, 6, 6 } }, 1e-3, "deep part box")
	lib.eq(#r3.json.result.containers, DEPTH + 1, "every folder/model holds the part")
	local r4 = lib.run({ "tree", path, "--json", "--max-depth", "0" })
	lib.eq(#r4.json.result.nodes, 1, "max-depth 0 lists the root only")
	local _ = p
end

tests.adversarial_dotted_duplicate_and_huge_names = function()
	local dm, ws = lib.newPlace()
	local dotted = lib.new("Model", ws, { Name = "v1.2.final" })
	lib.new("Part", dotted, { Name = "a.b", Size = roblox.Vector3.new(1, 1, 1), CFrame = roblox.CFrame.new(1, 0, 0) })
	lib.new("Part", dotted, { Name = "back\\slash", Size = roblox.Vector3.new(1, 1, 1), CFrame = roblox.CFrame.new(2, 0, 0) })
	lib.new("Part", dotted, { Name = "trailing.", Size = roblox.Vector3.new(1, 1, 1), CFrame = roblox.CFrame.new(3, 0, 0) })
	-- Duplicates: two "Twin" folders, the second holds the part.
	local t1 = lib.new("Folder", ws, { Name = "Twin" })
	local t2 = lib.new("Folder", ws, { Name = "Twin" })
	lib.new("Part", t2, { Name = "Only", Size = roblox.Vector3.new(1, 1, 1), CFrame = roblox.CFrame.new(9, 9, 9) })
	local _ = t1
	-- Huge name.
	local huge = string.rep("x", 100000)
	lib.new("Folder", ws, { Name = huge })
	-- Control characters and quotes in names must stay valid JSON.
	lib.new("Folder", ws, { Name = 'tab\there "quoted" \\ nl\nend' })
	local path = lib.gen("names.rbxl")
	lib.writePlace(path, dm)

	local r = lib.run({ "tree", path, "--json" })
	lib.eq(r.code, 0, "tree exit")
	lib.oneObject(r, R, "tree json")
	local nodes = r.json.result.nodes
	lib.check(lib.findBy(nodes, "path", "Workspace.v1\\.2\\.final.a\\.b") ~= nil, "dots escaped")
	lib.check(lib.findBy(nodes, "path", "Workspace.v1\\.2\\.final.back\\\\slash") ~= nil, "backslash escaped")
	lib.check(lib.findBy(nodes, "name", huge) ~= nil, "huge name kept whole")
	lib.check(lib.findBy(nodes, "name", 'tab\there "quoted" \\ nl\nend') ~= nil, "control chars round-trip")

	-- Every listed path resolves back to its node with --path.
	for _, target in { "Workspace.v1\\.2\\.final.a\\.b", "Workspace.v1\\.2\\.final.back\\\\slash", "Workspace.v1\\.2\\.final.trailing\\." } do
		local rb = lib.run({ "bounds", path, "--path", target, "--json" })
		lib.eq(rb.code, 0, "--path " .. target)
		lib.eq(rb.json.result.parts, 1, "one part at " .. target)
	end
	-- Unescaped dot splits the name: no child "v1".
	local rbad = lib.run({ "bounds", path, "--path", "Workspace.v1.2.final", "--json" })
	lib.eq(rbad.code, 2, "unescaped dotted path fails")
	lib.eq(rbad.json.details.missing_segment, "v1", "first missing segment")

	-- Duplicate names: first match wins, with a warning; the part is under the second twin.
	local rd = lib.run({ "bounds", path, "--path", "Workspace.Twin", "--json" })
	lib.eq(rd.code, 0, "duplicate path exit")
	lib.eq(rd.json.status, "empty", "first Twin has no parts")
	local w = lib.findBy(rd.json.warnings, "code", "AMBIGUOUS_PATH")
	lib.check(w ~= nil and w.matches == 2, "AMBIGUOUS_PATH warning with match count")
	local rall = lib.run({ "bounds", path, "--json" })
	lib.check(lib.findBy(rall.json.result.part_boxes, "path", "Workspace.Twin.Only") ~= nil, "part under the second twin still measured")
end

tests.adversarial_invalid_utf8_names = function()
	local dm, ws = lib.newPlace()
	local ok = pcall(function()
		lib.new("Folder", ws, { Name = "bad\255\254name" })
	end)
	local path = lib.gen("bad_utf8.rbxl")
	local okSer = pcall(function()
		lib.writePlace(path, dm)
	end)
	if not (ok and okSer) then
		return "SKIPPED: the installed Lune refuses to set or serialize a name with invalid UTF-8, so such a file cannot be generated (json.fixUtf8 is covered by unit_paths_and_json)"
	end
	local r = lib.run({ "tree", path, "--json" })
	lib.eq(r.code, 0, "exit")
	lib.oneObject(r, R, "json stays valid with invalid UTF-8 names")
	lib.check(lib.findBy(r.json.result.nodes, "name", "bad\u{FFFD}\u{FFFD}name") ~= nil, "replaced with U+FFFD")
end

tests.adversarial_model_multiple_roots_and_limit = function()
	local a = roblox.Instance.new("Part")
	a.Name = "Same"
	local b = roblox.Instance.new("Part")
	b.Name = "Same"
	b.CFrame = roblox.CFrame.new(100, 0, 0)
	local c = roblox.Instance.new("Folder")
	c.Name = "Other"
	local path = lib.gen("multi_root.rbxmx")
	lib.writeModel(path, { a, b, c })
	local r = lib.run({ "bounds", path, "--json" })
	lib.eq(r.code, 0, "exit")
	lib.eq(#r.json.result.roots, 3, "three roots")
	lib.eq(r.json.result.parts, 2, "two parts")
	local r2 = lib.run({ "tree", path, "--json", "--limit", "1" })
	lib.eq(#r2.json.result.nodes, 1, "limit 1")
	lib.eq(r2.json.result.truncated, true, "truncated")
	lib.eq(r2.json.result.nodes_examined, 3, "all examined")
	local r3 = lib.run({ "stats", path, "--json" })
	lib.eq(r3.json.result.counts.unanchored_top_level_parts, 2, "model roots count as top level")
end

tests.unit_paths_and_json = function()
	for _, name in { "a", "a.b", "a\\b", "\\.", "..", "x\\", "日本.語" } do
		local segs = paths.split(paths.join("Root", name))
		assert(segs)
		lib.eq(#segs, 2, "two segments for " .. name)
		lib.eq(segs[2], name, "round trip " .. name)
	end
	lib.check(paths.split("") == nil, "empty path invalid")
	lib.check(paths.split("a.") == nil, "trailing dot invalid")
	lib.check(paths.split("a\\x") == nil, "unknown escape invalid")
	-- JSON: full precision, NaN -> null, empty array, round trip through serde.
	local v = { a = 0.1, b = 1 / 3, c = 0 / 0, d = json.array(), e = {}, f = 2 ^ 60, g = -1e-300, h = "\u{0001}" }
	local s = json.encode(v)
	local back = serde.decode("json", s)
	lib.eq(back.a, 0.1, "0.1 exact")
	lib.eq(back.b, 1 / 3, "1/3 exact")
	lib.eq(back.c, nil, "NaN as null")
	lib.eq(back.f, 2 ^ 60, "2^60 exact")
	lib.eq(back.g, -1e-300, "tiny exact")
	lib.eq(back.h, "\u{0001}", "control char escaped")
	lib.contains(s, '"d":[]', "empty array")
	lib.contains(s, '"e":{}', "empty object")
	lib.eq(json.encode("bad\255x"), '"bad\u{FFFD}x"', "invalid UTF-8 replaced")
end

return tests
