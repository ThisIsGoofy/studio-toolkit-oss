--!strict
-- `stats`: counts by class family, heuristic flags, and a triangle hint that
-- is only filled from a real property, never estimated.

local roblox = require("@lune/roblox")

local json = require("../json")
local read = require("../read")
local walk = require("../walk")

local TRIANGLE_PROPS = { "TriangleCount", "Triangles", "NumTriangles", "TriCount" }

-- Threshold names that read a differently named count.
local METRIC_ALIASES: { [string]: string } = { parts = "parts_total" }

local function inc(t: { [string]: number }, k: string)
	t[k] = (t[k] or 0) + 1
end

return function(ctx: any)
	local warn = ctx.warn
	local counts = {
		instances = 0,
		parts_total = 0,
		meshparts = 0,
		unions = 0,
		terrain = 0,
		scripts_total = 0,
		lights = 0,
		particle_emitters = 0,
		beams = 0,
		trails = 0,
		sounds = 0,
		gui_roots = 0,
		gui_objects = 0,
		models = 0,
		folders = 0,
		unanchored_top_level_parts = 0,
	}
	local partClasses: { [string]: number } = {}
	local scriptClasses: { [string]: number } = {}
	local lightClasses: { [string]: number } = {}
	local guiRootClasses: { [string]: number } = {}

	-- Triangle hint: only if the reflection database exposes such a property.
	local db = roblox.getReflectionDatabase()
	local triProp: string? = nil
	local cname: string? = "MeshPart"
	while cname do
		local c = db:GetClass(cname)
		if not c then
			break
		end
		for _, n in TRIANGLE_PROPS do
			if c.Properties[n] then
				triProp = n
				break
			end
		end
		if triProp then
			break
		end
		cname = c.Superclass
	end
	local triSum = 0
	local triRead, triFailed = 0, 0

	-- Top level: direct children of Workspace (place) or the model's roots.
	local topLevelParents: { [any]: boolean } = {}
	for _, s in ctx.starts do
		if s.inst.ClassName == "Workspace" then
			topLevelParents[s.inst] = true
		end
	end
	local rootSet: { [any]: boolean } = {}
	if ctx.file_kind == "model" and not ctx.has_path then
		for _, s in ctx.starts do
			rootSet[s.inst] = true
		end
	end

	walk.preorder(ctx.starts, nil, function(node)
		local inst = node.inst
		local cls = inst.ClassName
		counts.instances += 1
		if inst:IsA("BasePart") then
			if cls == "Terrain" then
				counts.terrain += 1
			else
				counts.parts_total += 1
				inc(partClasses, cls)
				if cls == "MeshPart" then
					counts.meshparts += 1
					if triProp then
						local v, ok = read.prop(inst, triProp, warn, node.path)
						if ok and type(v) == "number" then
							triSum += v
							triRead += 1
						else
							triFailed += 1
						end
					end
				elseif inst:IsA("UnionOperation") then
					counts.unions += 1
				end
				local parent = inst.Parent
				if rootSet[inst] or (parent and topLevelParents[parent]) then
					local anchored, ok = read.prop(inst, "Anchored", warn, node.path)
					if ok and anchored == false then
						counts.unanchored_top_level_parts += 1
					end
				end
			end
		elseif inst:IsA("LuaSourceContainer") then
			counts.scripts_total += 1
			inc(scriptClasses, cls)
		elseif inst:IsA("Light") then
			counts.lights += 1
			inc(lightClasses, cls)
		elseif cls == "ParticleEmitter" then
			counts.particle_emitters += 1
		elseif cls == "Beam" then
			counts.beams += 1
		elseif cls == "Trail" then
			counts.trails += 1
		elseif cls == "Sound" then
			counts.sounds += 1
		elseif cls == "ScreenGui" or cls == "SurfaceGui" or cls == "BillboardGui" then
			counts.gui_roots += 1
			inc(guiRootClasses, cls)
		elseif inst:IsA("GuiObject") then
			counts.gui_objects += 1
		elseif inst:IsA("Model") and not inst:IsA("WorldRoot") then
			counts.models += 1
		elseif cls == "Folder" then
			counts.folders += 1
		end
		return
	end, ctx.cap)

	local triangle
	if triProp == nil then
		triangle = {
			value = json.null,
			property = json.null,
			reason = string.format(
				"no MeshPart property in the installed reflection database (%s) exposes a triangle count; mesh data is not stored in the place file",
				tostring(db.Version)
			),
		}
	elseif triFailed > 0 then
		triangle = {
			value = json.null,
			property = triProp,
			reason = string.format("%d of %d MeshPart(s) did not give a readable %s", triFailed, counts.meshparts, triProp),
		}
	else
		triangle = { value = triSum, property = triProp, meshparts_read = triRead, reason = json.null }
	end

	local thresholds = ctx.thresholds
	local flags = json.array()
	local names = {}
	for k in thresholds do
		table.insert(names, k)
	end
	table.sort(names)
	for _, k in names do
		local metric = METRIC_ALIASES[k] or k
		local value = (counts :: any)[metric]
		if value == nil then
			warn:add("UNKNOWN_THRESHOLD", "threshold '" .. k .. "' names no counted metric; ignored")
		else
			table.insert(flags, {
				name = k .. "_over_threshold",
				metric = k,
				count_field = metric,
				value = value,
				op = ">",
				threshold = thresholds[k],
				triggered = value > thresholds[k],
			})
		end
	end

	local text = {
		string.format("instances %d, parts %d (meshparts %d, unions %d), models %d", counts.instances, counts.parts_total, counts.meshparts, counts.unions, counts.models),
		string.format("scripts %d, lights %d, particle emitters %d, beams %d, trails %d, sounds %d", counts.scripts_total, counts.lights, counts.particle_emitters, counts.beams, counts.trails, counts.sounds),
		string.format("gui roots %d, gui objects %d, unanchored top-level parts %d", counts.gui_roots, counts.gui_objects, counts.unanchored_top_level_parts),
		"triangles: " .. (if triangle.value ~= json.null then tostring(triangle.value) else "unknown (" .. triangle.reason .. ")"),
	}
	for _, f in flags do
		table.insert(text, string.format("%s %s = %s (flag when > %s)", if f.triggered then "FLAG" else "ok  ", f.metric, tostring(f.value), tostring(f.threshold)))
	end

	return {
		status = "ok",
		result = {
			counts = counts,
			part_classes = partClasses,
			script_classes = scriptClasses,
			light_classes = lightClasses,
			gui_root_classes = guiRootClasses,
			triangle_hint = triangle,
			thresholds = thresholds,
			flags = flags,
		},
		text = text,
	}
end
