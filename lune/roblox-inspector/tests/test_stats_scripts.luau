--!strict
local roblox = require("@lune/roblox")
local lib = require("./lib")

local R = "tig.inspect-result/v0"
local MARKER = "SECRET_SOURCE_MARKER_7f3a"

-- Ground truth for stats: what the fixture creates.
local SPEC = {
	top_parts_unanchored = 3,
	top_parts_anchored = 2,
	model_parts = 4, -- inside models, unanchored, not top level
	meshparts = 2,
	unions = 1,
	wedges = 1,
	scripts = { Script = 2, LocalScript = 1, ModuleScript = 3 },
	lights = { PointLight = 2, SpotLight = 1, SurfaceLight = 1 },
	particle_emitters = 3,
	beams = 2,
	trails = 1,
	sounds = 2,
	models = 2,
	gui_roots = 1,
	gui_objects = 2,
}

local function buildStats(path: string)
	local dm, ws = lib.newPlace()
	local rs = dm:GetService("ReplicatedStorage")
	for i = 1, SPEC.top_parts_unanchored do
		lib.new("Part", ws, { Name = "Loose" .. i, Anchored = false })
	end
	for i = 1, SPEC.top_parts_anchored do
		lib.new("Part", ws, { Name = "Fixed" .. i, Anchored = true })
	end
	local m1 = lib.new("Model", ws, { Name = "M1" })
	local m2 = lib.new("Model", m1, { Name = "M2" })
	for i = 1, SPEC.model_parts do
		lib.new("Part", if i % 2 == 0 then m1 else m2, { Name = "Inner" .. i, Anchored = false })
	end
	for i = 1, SPEC.meshparts do
		lib.new("MeshPart", m1, { Name = "Mesh" .. i, Anchored = true })
	end
	lib.new("UnionOperation", m2, { Name = "U", Anchored = true })
	lib.new("WedgePart", m2, { Name = "W", Anchored = true })
	local holder = lib.new("Part", m1, { Name = "Holder", Anchored = true })
	for class, n in SPEC.scripts do
		for i = 1, n do
			lib.new(class, if class == "ModuleScript" then rs else holder, { Name = class .. i })
		end
	end
	for class, n in SPEC.lights do
		for i = 1, n do
			lib.new(class, holder, { Name = class .. i })
		end
	end
	for i = 1, SPEC.particle_emitters do
		lib.new("ParticleEmitter", holder, { Name = "PE" .. i })
	end
	for i = 1, SPEC.beams do
		lib.new("Beam", holder, { Name = "B" .. i })
	end
	for i = 1, SPEC.trails do
		lib.new("Trail", holder, { Name = "T" .. i })
	end
	for i = 1, SPEC.sounds do
		lib.new("Sound", holder, { Name = "S" .. i })
	end
	local sg = lib.new("ScreenGui", dm:GetService("StarterGui"), { Name = "Hud" })
	local f = lib.new("Frame", sg, { Name = "F" })
	lib.new("TextLabel", f, { Name = "L" })
	lib.writePlace(path, dm)
end

local function sum(t: { [string]: number }): number
	local s = 0
	for _, v in t do
		s += v
	end
	return s
end

local tests = {}

tests.stats_counts = function()
	local path = lib.gen("stats_counts.rbxl")
	buildStats(path)
	local r = lib.run({ "stats", path, "--json" })
	lib.eq(r.code, 0, "exit")
	lib.oneObject(r, R, "stats json")
	local c = r.json.result.counts
	-- Holder is a Part too.
	local partsTotal = SPEC.top_parts_unanchored + SPEC.top_parts_anchored + SPEC.model_parts + SPEC.meshparts + SPEC.unions + SPEC.wedges + 1
	lib.eq(c.parts_total, partsTotal, "parts_total")
	lib.eq(c.meshparts, SPEC.meshparts, "meshparts")
	lib.eq(c.unions, SPEC.unions, "unions")
	lib.eq(c.scripts_total, sum(SPEC.scripts), "scripts_total")
	for class, n in SPEC.scripts do
		lib.eq(r.json.result.script_classes[class], n, "scripts " .. class)
	end
	lib.eq(c.lights, sum(SPEC.lights), "lights")
	for class, n in SPEC.lights do
		lib.eq(r.json.result.light_classes[class], n, "lights " .. class)
	end
	lib.eq(c.particle_emitters, SPEC.particle_emitters, "particle emitters")
	lib.eq(c.beams, SPEC.beams, "beams")
	lib.eq(c.trails, SPEC.trails, "trails")
	lib.eq(c.sounds, SPEC.sounds, "sounds")
	lib.eq(c.models, SPEC.models, "models")
	lib.eq(c.gui_roots, SPEC.gui_roots, "gui roots")
	lib.eq(c.gui_objects, SPEC.gui_objects, "gui objects")
	lib.eq(c.unanchored_top_level_parts, SPEC.top_parts_unanchored, "unanchored top-level parts")
	lib.eq(r.json.result.part_classes.Part, SPEC.top_parts_unanchored + SPEC.top_parts_anchored + SPEC.model_parts + 1, "Part class count")
	lib.eq(r.json.result.part_classes.WedgePart, SPEC.wedges, "WedgePart class count")
	-- Triangle hint: never invented.
	local tri = r.json.result.triangle_hint
	if tri.value == nil then
		lib.check(type(tri.reason) == "string" and #tri.reason > 0, "null triangle hint has a reason")
	else
		lib.check(type(tri.property) == "string", "triangle hint names its property")
	end
	-- Thresholds echoed, defaults and overrides.
	local th = r.json.result.thresholds
	lib.eq(th.parts, 10000, "default parts threshold echoed")
	lib.eq(th.particle_emitters, 200, "default emitter threshold echoed")
	lib.eq(th.lights, 100, "default light threshold echoed")
	lib.eq(r.json.params.thresholds.parts, 10000, "thresholds in params")
	local unanch = lib.findBy(r.json.result.flags, "metric", "unanchored_top_level_parts")
	lib.check(unanch ~= nil and unanch.triggered == true and unanch.threshold == 0, "unanchored flag triggered at > 0")
	local partsFlag = lib.findBy(r.json.result.flags, "metric", "parts")
	lib.check(partsFlag ~= nil and partsFlag.triggered == false, "parts flag not triggered")

	local r2 = lib.run({ "stats", path, "--json", "--threshold", "parts=5", "--threshold=lights=3.5" })
	lib.eq(r2.code, 0, "override exit")
	lib.eq(r2.json.result.thresholds.parts, 5, "override echoed")
	lib.eq(r2.json.result.thresholds.lights, 3.5, "fractional override echoed")
	local pf = lib.findBy(r2.json.result.flags, "metric", "parts")
	lib.check(pf.triggered == true and pf.value == partsTotal, "parts flag triggered with override")
	local lf = lib.findBy(r2.json.result.flags, "metric", "lights")
	lib.check(lf.triggered == true, "lights flag triggered with override")

	local r3 = lib.run({ "stats", path, "--json", "--threshold", "parts=lots" })
	lib.eq(r3.code, 2, "bad threshold exit 2")
	lib.eq(r3.json.code, "ARGUMENT_INVALID", "bad threshold code")
end

local function buildScripts(path: string)
	local dm, ws = lib.newPlace()
	local sss = dm:GetService("ServerScriptService")
	lib.new("Script", sss, { Name = "Main", Source = "print('" .. MARKER .. "')\n" })
	local ls = lib.new("LocalScript", ws, { Name = "Client", Source = "-- " .. MARKER .. " local\nreturn 1" })
	ls.Disabled = true
	lib.new("ModuleScript", ws, { Name = "Mod", Source = "return {" .. MARKER .. " = true}" })
	lib.writePlace(path, dm)
end

tests.scripts_no_source_by_default = function()
	local path = lib.gen("scripts_src.rbxl")
	buildScripts(path)
	for _, cmd in { "scripts", "tree", "assets", "stats", "gui", "bounds" } do
		for _, mode in { true, false } do
			local args = { cmd, path }
			if mode then
				table.insert(args, "--json")
			end
			local r = lib.run(args)
			lib.check(r.code == 0, cmd .. " exit 0 (got " .. r.code .. ")")
			lib.check(not string.find(r.stdout, MARKER, 1, true), cmd .. " stdout must not contain source text")
			lib.check(not string.find(r.stderr, MARKER, 1, true), cmd .. " stderr must not contain source text")
		end
	end
	local r = lib.run({ "scripts", path, "--json" })
	local res = r.json.result
	lib.eq(res.script_count, 3, "three scripts")
	lib.eq(res.source_shown, false, "source_shown false")
	local main = lib.findBy(res.scripts, "path", "ServerScriptService.Main")
	lib.check(main ~= nil and main.source == nil, "no source field")
	assert(main)
	lib.eq(main.source_length, #("print('" .. MARKER .. "')\n"), "source length")
	lib.eq(main.enabled, true, "Script enabled")
	local client = lib.findBy(res.scripts, "path", "Workspace.Client")
	assert(client)
	lib.eq(client.enabled, false, "LocalScript disabled")
	lib.eq(client.disabled, true, "LocalScript Disabled=true")
	local mod = lib.findBy(res.scripts, "path", "Workspace.Mod")
	assert(mod)
	lib.eq(mod.enabled, nil, "ModuleScript has no Enabled")

	local r2 = lib.run({ "scripts", path, "--json", "--show-source" })
	lib.eq(r2.code, 0, "--show-source exit")
	lib.contains(r2.stdout, MARKER, "--show-source shows the source")
	local m2 = lib.findBy(r2.json.result.scripts, "path", "ServerScriptService.Main")
	lib.eq(m2.source, "print('" .. MARKER .. "')\n", "exact source with --show-source")

	local r3 = lib.run({ "tree", path, "--show-source", "--json" })
	lib.eq(r3.code, 2, "--show-source rejected outside scripts")
end

return tests
