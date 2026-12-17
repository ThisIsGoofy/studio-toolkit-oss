--!strict
local roblox = require("@lune/roblox")
local lib = require("./lib")
local readmod = require("../src/read")
local warnings = require("../src/warnings")

local R = "tig.inspect-result/v0"

-- Ground truth: each entry is one reference that the fixture sets.
-- `props` lists the property names the reference may be reported under
-- (Lune migrates some ContentId properties to Content on load).
local REFS = {
	{ id = "1001", kind = "mesh", class = "MeshPart", name = "Rock", prop = "MeshId", value = "rbxassetid://1001", props = { "MeshId", "MeshContent" } },
	{ id = "1002", kind = "texture", class = "MeshPart", name = "Rock", prop = "TextureID", value = "http://www.roblox.com/asset/?id=1002", props = { "TextureID", "TextureContent" } },
	{ id = "1003", kind = "texture", class = "Decal", name = "Sticker", prop = "Texture", value = "1003", props = { "Texture", "TextureContent" } },
	{ id = "1003", kind = "texture", class = "Decal", name = "Sticker2", prop = "Texture", value = "rbxassetid://1003", props = { "Texture", "TextureContent" } },
	{ id = "1004", kind = "sound", class = "Sound", name = "Boom", prop = "SoundId", value = "https://www.roblox.com/asset/?id=1004", props = { "SoundId", "AudioContent" } },
	{ id = "1005", kind = "animation", class = "Animation", name = "Wave", prop = "AnimationId", value = "rbxassetid://1005", props = { "AnimationId", "AnimationContent" } },
	{ id = "1006", kind = "sound", class = "Sound", name = "Hum", prop = "AudioContent", value = "content:1006", props = { "AudioContent" } },
	{ id = "1007", kind = "image", class = "ImageLabel", name = "Icon", prop = "ImageContent", value = "contenturi:rbxassetid://1007", props = { "ImageContent", "Image" } },
	{ id = "1008", kind = "texture", class = "Texture", name = "Tiles", prop = "Texture", value = "http://www.roblox.com/asset?id=1008", props = { "Texture", "TextureContent", "ColorMapContent" } },
}

local function build(path: string, asModel: boolean)
	local dm, ws = lib.newPlace()
	local holder = lib.new("Model", ws, { Name = "Holder" })
	local made: { [string]: any } = {}
	for _, ref in REFS do
		local inst = made[ref.name]
		if not inst then
			local parent = holder
			if ref.class == "ImageLabel" then
				local sg = made.Gui or lib.new("ScreenGui", holder, { Name = "Gui" })
				made.Gui = sg
				parent = sg
			elseif ref.class == "Decal" or ref.class == "Texture" then
				local base = made.Base or lib.new("Part", holder, { Name = "Base" })
				made.Base = base
				parent = base
			end
			inst = lib.new(ref.class, parent, { Name = ref.name })
			made[ref.name] = inst
		end
		local v: any = ref.value
		if string.sub(v, 1, 8) == "content:" then
			v = roblox.Content.fromAssetId(tonumber(string.sub(v, 9)) :: number)
		elseif string.sub(v, 1, 11) == "contenturi:" then
			v = roblox.Content.fromUri(string.sub(v, 12))
		end
		inst[ref.prop] = v
	end
	if asModel then
		lib.writeModel(path, { holder })
	else
		lib.writePlace(path, dm)
	end
end

local function expectedPath(ref: any, asModel: boolean): string
	local prefix = if asModel then "Holder" else "Workspace.Holder"
	if ref.class == "ImageLabel" then
		return prefix .. ".Gui." .. ref.name
	elseif ref.class == "Decal" or ref.class == "Texture" then
		return prefix .. ".Base." .. ref.name
	end
	return prefix .. "." .. ref.name
end

local tests = {}

tests.assets_inventory = function()
	for _, case in { { "rbxl", false }, { "rbxlx", false }, { "rbxm", true }, { "rbxmx", true } } do
		local ext, asModel = case[1], case[2]
		local path = lib.gen("assets_inventory." .. ext)
		build(path, asModel)
		local r = lib.run({ "assets", path, "--json" })
		lib.eq(r.code, 0, "exit " .. ext)
		lib.oneObject(r, R, "assets json " .. ext)
		local res = r.json.result
		-- Expected set of ids with their references.
		local expIds: { [string]: { any } } = {}
		local nExp = 0
		for _, ref in REFS do
			if not expIds[ref.id] then
				expIds[ref.id] = {}
				nExp += 1
			end
			table.insert(expIds[ref.id], ref)
		end
		lib.eq(res.asset_count, nExp, "exact asset count " .. ext)
		lib.eq(res.asset_count_with_id, nExp, "every asset parsed to an id " .. ext)
		lib.eq(#res.assets, nExp, "listed assets " .. ext)
		local refTotal = 0
		for _, a in res.assets do
			local exp = expIds[a.id]
			lib.check(exp ~= nil, "unexpected asset id " .. tostring(a.id) .. " in " .. ext)
			assert(exp)
			lib.eq(a.kind, exp[1].kind, "kind of " .. a.id)
			lib.eq(#a.references, #exp, "reference count of " .. a.id .. " " .. ext)
			refTotal += #a.references
			for _, e in exp do
				local p = expectedPath(e, asModel)
				local found = nil
				for _, ref in a.references do
					if ref.instance_path == p then
						found = ref
					end
				end
				lib.check(found ~= nil, "reference at " .. p .. " for " .. a.id)
				assert(found)
				lib.check(table.find(e.props, found.property) ~= nil, "property " .. tostring(found.property) .. " for " .. a.id)
				lib.eq(found.kind, e.kind, "reference kind " .. a.id)
			end
			lib.check(a.property ~= nil and a.instance_path ~= nil, "first reference echoed on the asset")
		end
		lib.eq(res.reference_count, #REFS, "total references " .. ext)
		lib.eq(refTotal, #REFS, "references listed " .. ext)
		-- All three URL forms were recognised.
		local forms = {}
		for _, a in res.assets do
			for _, ref in a.references do
				forms[ref.form] = true
			end
		end
		lib.check(forms.rbxassetid and forms.http and forms.numeric, "all three URL forms seen in " .. ext)
	end
end

tests.assets_unparsed_and_empty = function()
	local dm, ws = lib.newPlace()
	local mp = lib.new("MeshPart", ws, { Name = "Local" })
	mp.MeshId = "rbxasset://fonts/rocket.mesh"
	local path = lib.gen("assets_unparsed.rbxl")
	lib.writePlace(path, dm)
	local r = lib.run({ "assets", path, "--json" })
	lib.eq(r.code, 0, "exit")
	local a = r.json.result.assets[1]
	lib.check(a ~= nil and a.id == nil and a.uri == "rbxasset://fonts/rocket.mesh", "non-numeric URI kept with id null")
	lib.eq(a.references[1].form, "unparsed", "form unparsed")

	local dm2, ws2 = lib.newPlace()
	lib.new("Folder", ws2, { Name = "F" })
	local path2 = lib.gen("assets_empty.rbxl")
	lib.writePlace(path2, dm2)
	local r2 = lib.run({ "assets", path2, "--json" })
	lib.eq(r2.code, 0, "empty exit")
	lib.eq(r2.json.status, "empty", "empty status")
	lib.eq(#r2.json.result.assets, 0, "no assets")
	lib.check(string.find(r2.stdout, '"assets":[]', 1, true) ~= nil, "empty list encodes as []")
end

tests.guarded_property_reads = function()
	-- 1. In memory: a fresh Sound's SoundId has no stored value in Lune 0.10.5.
	local s = roblox.Instance.new("Sound")
	local w = warnings.new()
	local v, ok = readmod.prop(s, "SoundId", w, "Probe.Sound")
	if ok then
		lib.check(v == nil or type(v) == "string", "SoundId read returned a string")
	else
		lib.eq(w:total(), 1, "failing read recorded as a warning")
		local item = w:list()[1]
		-- "missing default value" is an unset property (review fix 9): info severity.
		lib.eq(item.code, "UNSET_PROPERTY", "warning code")
		lib.eq(item.severity, "info", "unset property is low severity")
		lib.eq(item.paths[1], "Probe.Sound", "warning carries the instance path")
	end
	-- A property no class has: must be a warning, never a crash.
	local _, ok2 = readmod.prop(s, "DefinitelyNotAProperty", w, "Probe.Sound")
	lib.eq(ok2, false, "unknown property read fails softly")
	local real = lib.findBy(w:list(), "code", "PROPERTY_READ_FAILED")
	lib.check(real ~= nil and real.severity == "warning", "a real read failure stays a PROPERTY_READ_FAILED warning")

	-- 2. Through the CLI: a place with a Sound whose SoundId was never set,
	-- and one set through SoundId.
	local dm, ws = lib.newPlace()
	lib.new("Sound", ws, { Name = "Unset" })
	local set = lib.new("Sound", ws, { Name = "Set" })
	set.SoundId = "rbxassetid://4242"
	local path = lib.gen("guarded_reads.rbxl")
	lib.writePlace(path, dm)
	for _, cmd in { "assets", "stats", "tree" } do
		local r = lib.run({ cmd, path, "--json" })
		lib.eq(r.code, 0, cmd .. " does not crash")
		lib.oneObject(r, R, cmd .. " json")
	end
	local r = lib.run({ "assets", path, "--json" })
	local found = false
	for _, a in r.json.result.assets do
		if a.id == "4242" then
			found = true
		end
	end
	local soundIdWarned = false
	for _, wi in r.json.warnings do
		if (wi.code == "PROPERTY_READ_FAILED" or wi.code == "UNSET_PROPERTY") and wi.property == "SoundId" then
			soundIdWarned = true
			lib.check(#wi.paths > 0, "warning names instance paths")
		end
	end
	-- Either the SoundId value is found (through SoundId or AudioContent) or a warning is given.
	lib.check(found or soundIdWarned, "SoundId either read or warned")
	lib.check(found, "the set sound id is still inventoried (via the migrated AudioContent)")
end

return tests
