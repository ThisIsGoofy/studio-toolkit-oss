--!strict
-- Regression tests for the 2026-12-16 independent review (one or more per
-- fix). JSON checks use the strict decoder (lib.run -> r.strict), which
-- keeps nulls, so a missing key cannot pass as nil.

local fs = require("@lune/fs")
local roblox = require("@lune/roblox")
local lib = require("./lib")

local R = "tig.inspect-result/v0"
local NULL = lib.NULL
local ENVELOPE = { "schema", "tool", "tool_version", "command", "status", "input", "params", "warnings", "result" }

local function hand(path: string, body: string)
	fs.writeFile(path, body)
end

local tests = {}

-- Fix 1: explicit nulls for documented fields.
tests.review1_explicit_nulls = function()
	local dm, ws = lib.newPlace()
	lib.new("Folder", ws, { Name = "Empty" })
	lib.new("ModuleScript", ws, { Name = "Mod", Source = "return 1" })
	local mp = lib.new("MeshPart", ws, { Name = "Local" })
	mp.MeshId = "rbxasset://fonts/rocket.mesh"
	local path = lib.gen("r1_nulls.rbxl")
	lib.writePlace(path, dm)

	for _, cmd in { "tree", "assets", "bounds", "gui", "stats", "scripts" } do
		local r = lib.run({ cmd, path, "--json", "--no-hash" })
		lib.check(r.strict ~= nil, cmd .. ": strict decode (" .. tostring(r.strict_error) .. ")")
		lib.keys(r.strict, ENVELOPE, cmd .. " envelope")
		lib.keys(r.strict.input, { "path", "size", "sha256", "kind", "encoding" }, cmd .. " input", { "sha256" })
		lib.keys(r.strict.params, { "path", "limit", "no_hash", "max_path_length" }, cmd .. " params", { "path", "limit" })
	end
	local rs = lib.run({ "stats", path, "--json" })
	lib.keys(rs.strict.result.triangle_hint, { "value", "property", "reason" }, "triangle_hint", { "value" })
	lib.check(type(rs.strict.result.triangle_hint.reason) == "string", "triangle reason is a string")

	local rb = lib.run({ "bounds", path, "--json", "--path", "Workspace.Empty" })
	lib.eq(rb.strict.status, "empty", "empty bounds")
	lib.keys(rb.strict.result.bounds, { "path", "min", "max", "size", "parts" }, "empty box", { "min", "max", "size" })
	lib.keys(rb.strict.result.roots[1], { "path", "class", "min", "max", "size", "parts" }, "empty root box", { "min", "max", "size" })

	local rsc = lib.run({ "scripts", path, "--json" })
	local mod = lib.findBy(rsc.strict.result.scripts, "name", "Mod")
	lib.keys(mod, { "name", "class", "path", "enabled", "disabled", "source_length" }, "ModuleScript entry", { "enabled", "disabled" })

	local ra = lib.run({ "assets", path, "--json" })
	local a = ra.strict.result.assets[1]
	lib.keys(a, { "id", "uri", "kind", "kinds", "property", "instance_path", "reference_count", "references", "references_truncated" }, "unparsed asset", { "id" })

	local re = lib.run({ "--json" })
	lib.keys(re.strict, { "schema", "tool", "command", "code", "exit_code", "message", "details" }, "error object", { "command" })
end

-- Fix 2: asset ids in non-Content properties.
tests.review2_numeric_asset_properties = function()
	local dm, ws = lib.newPlace()
	local hd = lib.new("HumanoidDescription", ws, { Name = "HD" })
	hd.RunAnimation = 6003
	hd.Shirt = 6004
	hd.HatAccessory = "6005, 6006"
	hd.Face = 6007
	local cm = lib.new("CharacterMesh", ws, { Name = "CM" })
	cm.MeshId = 6010
	cm.BaseTextureId = 6012
	-- AudioPlayer.AssetId is in the allowlist, but Lune 0.10.5 does not write
	-- it to the file (it is lost on save), so it cannot be tested here;
	-- AudioPlayer.Asset is covered by review4_kinds.
	local okAD = pcall(function()
		local ad = lib.new("AccessoryDescription", hd, { Name = "AD" })
		ad.AssetId = 6013
	end)
	-- Lune 0.10.5's binary writer drops HumanoidDescription's accessory
	-- strings (HatAccessory etc.) on save; its XML writer keeps them. So the
	-- id-list form is checked on .rbxlx only.
	for _, ext in { "rbxlx", "rbxl" } do
		local path = lib.gen("r2_numeric." .. ext)
		lib.writePlace(path, dm)
		local r = lib.run({ "assets", path, "--json" })
		lib.eq(r.code, 0, "exit " .. ext)
		local exp = {
			["6003"] = { "animation", "RunAnimation", "number_property" },
			["6004"] = { "other", "Shirt", "number_property" },
			["6007"] = { "other", "Face", "number_property" },
			-- Lune migrates CharacterMesh's Int64 ids to *Content properties on
			-- load, so either name (and form) may carry them.
			["6010"] = { "mesh", "MeshId|MeshContent", "number_property|rbxassetid" },
			["6012"] = { "texture", "BaseTextureId|BaseTextureContent", "number_property|rbxassetid" },
		}
		if ext == "rbxlx" then
			exp["6005"] = { "other", "HatAccessory", "id_list" }
			exp["6006"] = { "other", "HatAccessory", "id_list" }
		end
		if okAD then
			exp["6013"] = { "other", "AssetId", "number_property" }
		end
		local n = 0
		for id, e in exp do
			n += 1
			local a = lib.findBy(r.strict.result.assets, "id", id)
			lib.check(a ~= nil, "asset " .. id .. " found in " .. ext)
			lib.eq(a.kind, e[1], "kind of " .. id)
			lib.check(table.find(string.split(e[2], "|"), a.property) ~= nil, "property of " .. id .. ": " .. tostring(a.property))
			lib.check(table.find(string.split(e[3], "|"), a.references[1].form) ~= nil, "form of " .. id .. ": " .. tostring(a.references[1].form))
		end
		-- Unset (0) ids are not assets: nothing else is reported.
		lib.eq(r.strict.result.asset_count, n, "no extra assets from zero-valued properties in " .. ext)
	end
end

-- Fix 3: rbxthumb:// and scheme-less forms.
tests.review3_uri_forms = function()
	local dm, ws = lib.newPlace()
	local p = lib.new("Part", ws, { Name = "P" })
	local forms = {
		{ "Thumb", "rbxthumb://type=Asset&id=1005&w=150&h=150", "1005", "rbxthumb" },
		{ "Avatar", "rbxthumb://type=AvatarHeadShot&id=77&w=48&h=48", nil, "unparsed" },
		{ "NoScheme", "www.roblox.com/asset/?id=1006", "1006", "schemeless" },
		{ "Delivery", "https://assetdelivery.roblox.com/v1/asset/?id=1004", "1004", "http" },
		{ "NoSlash", "http://www.roblox.com/asset?id=1007", "1007", "http" },
		{ "Spaced", " rbxassetid://1008 ", "1008", "rbxassetid" },
		{ "Foreign", "http://example.com/asset/?id=9", nil, "unparsed" },
		{ "LookAlike", "http://notroblox.com/asset/?id=10", nil, "unparsed" },
	}
	for _, f in forms do
		lib.new("Decal", p, { Name = f[1], Texture = f[2] })
	end
	local path = lib.gen("r3_forms.rbxl")
	lib.writePlace(path, dm)
	local r = lib.run({ "assets", path, "--json" })
	lib.eq(r.code, 0, "exit")
	for _, f in forms do
		local found = nil
		for _, a in r.strict.result.assets do
			for _, ref in a.references do
				if ref.instance_path == "Workspace.P." .. f[1] then
					found = { a = a, ref = ref }
				end
			end
		end
		lib.check(found ~= nil, "reference for " .. f[1])
		assert(found)
		if f[3] then
			lib.eq(found.a.id, f[3], "id for " .. f[1])
		else
			lib.eq(found.a.id, NULL, "no id for " .. f[1])
		end
		lib.eq(found.ref.form, f[4], "form for " .. f[1])
	end
end

-- Fix 4: kinds of EmissiveMaskContent, UnionOperation.AssetId, AudioPlayer.Asset.
tests.review4_kinds = function()
	local sa = roblox.Instance.new("SurfaceAppearance")
	sa.EmissiveMaskContent = roblox.Content.fromAssetId(9001)
	local u = roblox.Instance.new("UnionOperation")
	u.Name = "U"
	u.AssetId = "rbxassetid://9002"
	local mv = roblox.Instance.new("MaterialVariant")
	local mvOk = pcall(function()
		mv.EmissiveMaskContent = roblox.Content.fromAssetId(9003)
	end)
	local list = { sa, u, mv }
	local ap = roblox.Instance.new("AudioPlayer")
	local apOk = pcall(function()
		ap.Asset = "rbxassetid://9004"
	end)
	if apOk then
		table.insert(list, ap)
	end
	local path = lib.gen("r4_kinds.rbxm")
	lib.writeModel(path, list)
	local r = lib.run({ "assets", path, "--json" })
	lib.eq(r.code, 0, "exit")
	local function kindOf(id: string): string?
		local a = lib.findBy(r.strict.result.assets, "id", id)
		return a and a.kind
	end
	lib.eq(kindOf("9001"), "texture", "EmissiveMaskContent is a texture")
	lib.eq(kindOf("9002"), "mesh", "UnionOperation.AssetId is a mesh")
	if mvOk then
		lib.eq(kindOf("9003"), "texture", "MaterialVariant EmissiveMaskContent is a texture")
	end
	if apOk then
		lib.eq(kindOf("9004"), "sound", "AudioPlayer.Asset is a sound")
	end
end

-- Fix 5: --limit bounds every list; paths cannot make output quadratic.
tests.review5_limits_and_output_size = function()
	local dm, ws = lib.newPlace()
	local W = 3000
	for i = 1, W do
		local m = roblox.Instance.new("Model")
		m.Name = "M" .. i
		m.Parent = ws
		local p = roblox.Instance.new("Part")
		p.Parent = m
		local d = roblox.Instance.new("Decal")
		d.Texture = "rbxassetid://777"
		d.Parent = p
	end
	local wide = lib.gen("r5_wide.rbxl")
	lib.writePlace(wide, dm)
	local LIMIT = 10
	for _, cmd in { "tree", "assets", "bounds", "gui", "scripts" } do
		local r = lib.run({ cmd, wide, "--json", "--limit", tostring(LIMIT), "--max-depth", "10" })
		lib.check(r.code == 0 or r.code == 3, cmd .. " exit")
		lib.check(#r.stdout < 40000, cmd .. " output bounded by --limit (" .. #r.stdout .. " bytes)")
	end
	local ra = lib.run({ "assets", wide, "--json", "--limit", tostring(LIMIT) })
	local a = ra.strict.result.assets[1]
	lib.eq(a.reference_count, W, "all references counted")
	lib.eq(#a.references, LIMIT, "references capped by --limit")
	lib.eq(a.references_truncated, true, "references_truncated")
	local rb = lib.run({ "bounds", wide, "--json", "--limit", tostring(LIMIT) })
	lib.eq(#rb.strict.result.containers, LIMIT, "containers capped")
	lib.eq(rb.strict.result.containers_total, W + 1, "containers_total counts all (models + Workspace)")
	lib.eq(#rb.strict.result.part_boxes, LIMIT, "part boxes capped")
	lib.eq(rb.strict.result.truncated, true, "truncated")

	-- Deep: 4000 nested folders named "f". Full paths would total ~16 MB;
	-- capped paths keep each one under the cap plus a short tail.
	local DEPTH = 4000
	local root = roblox.Instance.new("Folder")
	root.Name = "f"
	local cur = root
	for _ = 1, DEPTH do
		local f = roblox.Instance.new("Folder")
		f.Name = "f"
		f.Parent = cur
		cur = f
	end
	lib.new("Part", cur, { Name = "deep", Size = roblox.Vector3.new(2, 2, 2), CFrame = roblox.CFrame.new(1, 1, 1) })
	local deep = lib.gen("r5_deep.rbxm")
	lib.writeModel(deep, { root })
	local rt = lib.run({ "tree", deep, "--json", "--max-depth", "100000" })
	lib.eq(rt.code, 0, "deep tree exit")
	local nodes = rt.strict.result.nodes
	lib.eq(#nodes, DEPTH + 2, "every level listed")
	local maxLen = 0
	for _, nd in nodes do
		maxLen = math.max(maxLen, #nd.path)
	end
	lib.check(maxLen <= 1024 + 64, "every path within the cap plus tail (max " .. maxLen .. ")")
	lib.check(#rt.stdout < 8 * 1024 * 1024, "deep tree output is linear (" .. #rt.stdout .. " bytes)")
	local last = nodes[#nodes]
	lib.eq(last.path_elided, true, "deepest path is elided")
	lib.contains(last.path, "\\~", "elision marker")
	lib.check(string.sub(last.path, -7) == ".f.deep", "tail kept: " .. string.sub(last.path, -20))
	-- An elided path is refused by --path with a clear message.
	local rbad = lib.run({ "bounds", deep, "--json", "--path", last.path })
	lib.eq(rbad.code, 2, "elided path refused")
	lib.contains(rbad.strict.message, "elision", "message explains elision")
	-- With --max-path-length 0 the full path is printed and resolves back.
	local rfull = lib.run({ "tree", deep, "--json", "--max-depth", "100000", "--max-path-length", "0", "--limit", "100000" })
	local full = rfull.strict.result.nodes[DEPTH + 2]
	lib.eq(full.path_elided, false, "full path not elided")
	lib.eq(#full.path, (DEPTH + 1) * 2 + 4, "full path length")
	local rres = lib.run({ "bounds", deep, "--json", "--path", full.path })
	lib.eq(rres.code, 0, "full deep path resolves")
	lib.boxNear(rres.strict.result.bounds, { min = { 0, 0, 0 }, max = { 2, 2, 2 } }, 1e-3, "deep part box")
end

-- Fix 6: duplicate siblings searched depth-first; empty names escaped.
tests.review6_duplicates_and_empty_names = function()
	local dm, ws = lib.newPlace()
	lib.new("Model", ws, { Name = "Dup" })
	local d2 = lib.new("Model", ws, { Name = "Dup" })
	lib.new("Part", d2, { Name = "InSecond", CFrame = roblox.CFrame.new(5, 5, 5), Size = roblox.Vector3.new(1, 1, 1) })
	local t1 = lib.new("Folder", ws, { Name = "Twin" })
	local t2 = lib.new("Folder", ws, { Name = "Twin" })
	lib.new("Part", t1, { Name = "Same", CFrame = roblox.CFrame.new(0, 0, 0), Size = roblox.Vector3.new(1, 1, 1) })
	lib.new("Part", t2, { Name = "Same", CFrame = roblox.CFrame.new(9, 0, 0), Size = roblox.Vector3.new(1, 1, 1) })
	local e = lib.new("Model", ws, { Name = "" })
	lib.new("Part", e, { Name = "", CFrame = roblox.CFrame.new(-3, 0, 0), Size = roblox.Vector3.new(2, 2, 2) })
	local path = lib.gen("r6_dups.rbxl")
	lib.writePlace(path, dm)

	local r = lib.run({ "bounds", path, "--json", "--path", "Workspace.Dup.InSecond" })
	lib.eq(r.code, 0, "found under the second Dup (no false 'no child')")
	lib.eq(r.strict.result.parts, 1, "one part")
	lib.check(lib.findBy(r.strict.warnings, "code", "AMBIGUOUS_PATH") == nil, "a single full match is not ambiguous")

	local r2 = lib.run({ "bounds", path, "--json", "--path", "Workspace.Twin.Same" })
	lib.eq(r2.code, 0, "twin path exit")
	local w = lib.findBy(r2.strict.warnings, "code", "AMBIGUOUS_PATH")
	lib.check(w ~= nil and w.matches == 2, "two full matches give AMBIGUOUS_PATH with matches=2")
	lib.boxNear(r2.strict.result.bounds, { min = { -0.5, -0.5, -0.5 }, max = { 0.5, 0.5, 0.5 } }, 1e-3, "first match in file order")

	local r3 = lib.run({ "bounds", path, "--json", "--path", "Workspace.Dup.Nope" })
	lib.eq(r3.code, 2, "missing under duplicates")
	lib.eq(r3.strict.details.missing_segment, "Nope", "missing segment")
	lib.eq(r3.strict.details.parent, "Workspace.Dup", "parent reached")

	local rt = lib.run({ "tree", path, "--json" })
	lib.check(lib.findBy(rt.strict.result.nodes, "path", "Workspace.\\e") ~= nil, "empty name printed as \\e")
	local emptyPart = lib.findBy(rt.strict.result.nodes, "path", "Workspace.\\e.\\e")
	lib.check(emptyPart ~= nil and emptyPart.name == "", "empty part path")
	-- Every printed path resolves back to its own node.
	for _, nd in rt.strict.result.nodes do
		local rr = lib.run({ "tree", path, "--json", "--path", nd.path, "--max-depth", "0" })
		lib.eq(rr.code, 0, "printed path resolves: " .. nd.path)
		lib.eq(rr.strict.result.nodes[1].class, nd.class, "same class for " .. nd.path)
	end
	local rb = lib.run({ "bounds", path, "--json", "--path", "Workspace.\\e.\\e" })
	lib.boxNear(rb.strict.result.bounds, { min = { -4, -1, -1 }, max = { -2, 1, 1 } }, 1e-3, "box of the empty-named part")
	-- A name that is literally "\e" stays distinct from the empty name.
	local dm2, ws2 = lib.newPlace()
	lib.new("Folder", ws2, { Name = "\\e" })
	lib.new("Folder", ws2, { Name = "" })
	local p2 = lib.gen("r6_literal_e.rbxl")
	lib.writePlace(p2, dm2)
	local rl = lib.run({ "tree", p2, "--json" })
	lib.check(lib.findBy(rl.strict.result.nodes, "path", "Workspace.\\\\e") ~= nil, "literal backslash-e escaped")
end

-- Fix 7: text mode escapes control characters in names.
tests.review7_text_control_chars = function()
	local dm, ws = lib.newPlace()
	lib.new("Part", ws, { Name = "evil\nWorkspace [Workspace] (999)\n\27[2J" })
	lib.new("Folder", ws, { Name = "c1\u{0085}bell\7" })
	local path = lib.gen("r7_ctl.rbxl")
	lib.writePlace(path, dm)
	for _, cmd in { "tree", "bounds", "stats", "assets" } do
		local r = lib.run({ cmd, path, "--path", "Workspace" })
		lib.check(r.code == 0, cmd .. " exit")
		lib.check(not string.find(r.stdout, "\27", 1, true), cmd .. ": no raw ESC in stdout")
		lib.check(not string.find(r.stderr, "\27", 1, true), cmd .. ": no raw ESC in stderr")
		lib.check(not string.find(r.stdout, "\u{0085}", 1, true), cmd .. ": no raw C1 control")
	end
	local r = lib.run({ "tree", path })
	local lines = 0
	for _ in string.gmatch(r.stdout, "\n") do
		lines += 1
	end
	lib.eq(lines, 3, "one line per node (Workspace, Part, Folder)")
	lib.contains(r.stdout, "evil\\x0AWorkspace [Workspace] (999)\\x0A\\x1B[2J", "escaped newline and ESC")
	lib.contains(r.stdout, "\\u{0085}", "escaped C1")
	-- Missing-path error with control chars in the requested name.
	local re = lib.run({ "tree", path, "--path", "Workspace.x\27[2J" })
	lib.eq(re.code, 2, "error exit")
	lib.check(not string.find(re.stderr, "\27", 1, true), "no raw ESC in the error message")
end

-- Fix 8: --help with --json, '--' end of options, --json=VALUE rejected.
tests.review8_cli_parsing = function()
	local h = lib.run({ "--help", "--json" })
	lib.eq(h.code, 0, "help exit")
	lib.check(h.strict ~= nil, "help is one JSON object (" .. tostring(h.strict_error) .. ")")
	lib.eq(h.strict.schema, "tig.help/v0", "help schema")
	lib.contains(h.strict.usage, "usage:", "usage text inside")
	local jv = lib.run({ "tree", "x.rbxl", "--json=1" })
	lib.eq(jv.code, 2, "--json=1 rejected")
	lib.eq(jv.strict.code, "ARGUMENT_INVALID", "--json=1 code")
	local sv = lib.run({ "scripts", "x.rbxl", "--json", "--show-source=yes" })
	lib.eq(sv.strict.code, "ARGUMENT_INVALID", "--show-source=yes rejected")

	local dm, ws = lib.newPlace()
	lib.new("Part", ws, { Name = "P" })
	local dashName = "-dash.rbxl"
	local real = lib.gen(dashName)
	lib.writePlace(real, dm)
	-- Run with the file name starting with '-' by passing it after '--'.
	local r = lib.run({ "tree", "--json", "--", real })
	lib.eq(r.code, 0, "file after -- (path " .. real .. ")")
	local bare = lib.run({ "tree", "--json", "-dash.rbxl" })
	lib.eq(bare.code, 2, "without --, a leading '-' is an option")
	lib.eq(bare.strict.code, "ARGUMENT_INVALID", "unknown option")
	local after = lib.run({ "tree", "--", real, "--json" })
	lib.eq(after.code, 2, "after --, '--json' is a positional argument (one too many)")
end

-- Fix 9: unset properties are a separate, low-severity counter.
tests.review9_unset_property_counter = function()
	local dm, ws = lib.newPlace()
	lib.new("Sound", ws, { Name = "Unset" })
	lib.new("Animation", ws, { Name = "A" })
	local path = lib.gen("r9_unset.rbxl")
	lib.writePlace(path, dm)
	local r = lib.run({ "assets", path, "--json" })
	lib.eq(r.code, 0, "exit")
	local unset = lib.findBy(r.strict.warnings, "code", "UNSET_PROPERTY")
	lib.check(unset ~= nil, "UNSET_PROPERTY reported")
	lib.eq(unset.severity, "info", "low severity")
	for _, w in r.strict.warnings do
		lib.check(w.code ~= "PROPERTY_READ_FAILED", "unset properties are not PROPERTY_READ_FAILED: " .. w.message)
		lib.keys(w, { "code", "severity", "message", "count", "paths", "paths_truncated" }, "warning fields")
	end
end

-- Fix 10: UNKNOWN_CLASS from a hand-written XML place; XML prolog and BOM.
tests.review10_unknown_class_and_xml_prolog = function()
	local body = '<roblox version="4"><Item class="Workspace" referent="W"><Properties><string name="Name">Workspace</string></Properties>'
		.. '<Item class="TotallyFakeClass" referent="R1"><Properties><string name="Name">Fake</string>'
		.. '<Content name="Texture"><url>rbxassetid://99</url></Content></Properties></Item>'
		.. '<Item class="Part" referent="R2"><Properties><string name="Name">P</string></Properties></Item>'
		.. "</Item></roblox>"
	local path = lib.gen("r10_unknown.rbxlx")
	hand(path, body)
	local r = lib.run({ "assets", path, "--json" })
	lib.eq(r.code, 0, "unknown class does not crash (stderr " .. r.stderr .. ")")
	local w = lib.findBy(r.strict.warnings, "code", "UNKNOWN_CLASS")
	lib.check(w ~= nil, "UNKNOWN_CLASS warning")
	lib.eq(w.paths[1], "Workspace.Fake", "warning path")
	lib.eq(w.class, "TotallyFakeClass", "warning class")
	local rt = lib.run({ "tree", path, "--json" })
	local fake = lib.findBy(rt.strict.result.nodes, "path", "Workspace.Fake")
	lib.check(fake ~= nil and fake.class == "TotallyFakeClass", "unknown class listed in tree")
	for _, cmd in { "bounds", "gui", "stats", "scripts" } do
		local rc = lib.run({ cmd, path, "--json" })
		lib.check(rc.code == 0, cmd .. " exit on unknown class")
	end

	-- XML declaration, comment, BOM and leading whitespace before <roblox>.
	for i, prefix in { '<?xml version="1.0" encoding="utf-8"?>\n', "\239\187\191", '\239\187\191  <?xml version="1.0"?>\n<!-- made by hand -->\n' } do
		local p = lib.gen("r10_prolog" .. i .. ".rbxlx")
		hand(p, prefix .. body)
		local rp = lib.run({ "tree", p, "--json" })
		lib.eq(rp.code, 0, "prolog variant " .. i .. " parses (" .. rp.stderr .. ")")
		lib.eq(rp.strict.input.encoding, "xml", "xml encoding")
		lib.eq(rp.strict.input.size, #(prefix .. body), "size of the original bytes")
	end
end

return tests
