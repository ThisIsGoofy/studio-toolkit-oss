--!strict
-- `assets`: every asset reference in instance properties.
--
-- Scanned properties:
--  1. every property whose reflection datatype is ContentId, Content or Font,
--     on the class and all its superclasses;
--  2. an allowlist of properties that hold asset ids as plain numbers or as
--     comma-separated id strings (NUMERIC_IDS / ID_LISTS / ID_PATTERNS below):
--     HumanoidDescription animations, clothing, body parts and accessories,
--     Accessory/BodyPart/MakeupDescription.AssetId, CharacterMesh ids,
--     StarterPlayer.GameSettingsAssetID*, Avatar*Rules.Custom*Id and
--     AudioPlayer.AssetId. A number <= 0 means "no asset" and is skipped.

local roblox = require("@lune/roblox")

local json = require("../json")
local read = require("../read")
local walk = require("../walk")

local N = json.N
local ASSET_TYPES = { ContentId = true, Content = true, Font = true }

-- Exact (class, property) -> kind for numeric id properties.
local NUMERIC_IDS: { [string]: { [string]: string } } = {
	HumanoidDescription = {
		ClimbAnimation = "animation",
		FallAnimation = "animation",
		IdleAnimation = "animation",
		JumpAnimation = "animation",
		MoodAnimation = "animation",
		RunAnimation = "animation",
		SwimAnimation = "animation",
		WalkAnimation = "animation",
		Face = "other",
		Head = "other",
		Torso = "other",
		LeftArm = "other",
		RightArm = "other",
		LeftLeg = "other",
		RightLeg = "other",
		GraphicTShirt = "other",
		Shirt = "other",
		Pants = "other",
	},
	AccessoryDescription = { AssetId = "other" },
	BodyPartDescription = { AssetId = "other" },
	MakeupDescription = { AssetId = "other" },
	CharacterMesh = { MeshId = "mesh", BaseTextureId = "texture", OverlayTextureId = "texture" },
	AudioPlayer = { AssetId = "sound" },
}

-- (class, property) holding comma-separated asset ids.
local ID_LISTS: { [string]: { [string]: string } } = {
	HumanoidDescription = {
		BackAccessory = "other",
		FaceAccessory = "other",
		FrontAccessory = "other",
		HairAccessory = "other",
		HatAccessory = "other",
		NeckAccessory = "other",
		ShouldersAccessory = "other",
		WaistAccessory = "other",
	},
}

-- (class, property-name pattern) -> kind, for families of numeric ids.
local ID_PATTERNS: { { class: string, pattern: string, kind: string } } = {
	{ class = "StarterPlayer", pattern = "^GameSettingsAssetID", kind = "other" },
	{ class = "AvatarAnimationRules", pattern = "^Custom.*AnimationId$", kind = "animation" },
	{ class = "AvatarBodyRules", pattern = "^Custom.*Id$", kind = "other" },
	{ class = "AvatarClothingRules", pattern = "^Custom.*Id$", kind = "other" },
	{ class = "AvatarAccessoryRules", pattern = "^Custom.*Id$", kind = "other" },
}

-- Content properties whose kind the name heuristic would get wrong.
local KIND_OVERRIDES: { [string]: string } = {
	["PartOperation.AssetId"] = "mesh", -- CSG (union/negate/intersect) mesh data asset
	["AudioPlayer.Asset"] = "sound",
	["VideoFrame.Video"] = "other",
}

local function kindByName(prop: string, datatype: string): string
	local p = string.lower(prop)
	if datatype == "Font" or string.find(p, "font", 1, true) then
		return "font"
	elseif string.find(p, "mesh", 1, true) then
		return "mesh"
	elseif string.find(p, "sound", 1, true) or string.find(p, "audio", 1, true) then
		return "sound"
	elseif string.find(p, "animation", 1, true) then
		return "animation"
	elseif string.find(p, "image", 1, true) then
		return "image"
	elseif
		string.find(p, "texture", 1, true)
		or string.find(p, "map", 1, true)
		or string.find(p, "emissive", 1, true)
		or string.find(p, "mask", 1, true)
		or string.find(p, "skybox", 1, true)
		or string.find(p, "template", 1, true)
		or string.find(p, "graphic", 1, true)
	then
		return "texture"
	end
	return "other"
end

local function queryParam(query: string, name: string): string?
	for k, v in string.gmatch(query, "([^&=?]+)=([^&]*)") do
		if string.lower(k) == name then
			return v
		end
	end
	return nil
end

-- Parses a URI into (id, form). id is a decimal string or nil.
local function parseUri(uri: string): (string?, string)
	local s = string.gsub(uri, "^%s+", "")
	s = string.gsub(s, "%s+$", "")
	local lower = string.lower(s)
	local id = string.match(lower, "^rbxassetid://(%d+)")
	if id then
		return id, "rbxassetid"
	end
	if string.sub(lower, 1, 11) == "rbxthumb://" then
		-- rbxthumb://type=Asset&id=N&w=..&h=..: only type=Asset names an asset
		-- id; other types (Avatar, GameIcon, BadgeIcon...) name user, place or
		-- badge ids, which are kept unparsed.
		local q = string.sub(lower, 12)
		local t = queryParam(q, "type")
		local tid = queryParam(q, "id")
		if t == "asset" and tid and string.match(tid, "^%d+$") then
			return tid, "rbxthumb"
		end
		return nil, "unparsed"
	end
	-- http(s)://<host>.roblox.com/...?id=N, and the same without a scheme.
	local host = string.match(lower, "^https?://([%w%.%-]+)/") or string.match(lower, "^([%w%.%-]*roblox%.com)/")
	if host and (host == "roblox.com" or string.sub(host, -11) == ".roblox.com") then
		id = string.match(lower, "[%?&]id=(%d+)")
		if id then
			return id, if string.match(lower, "^https?://") then "http" else "schemeless"
		end
	end
	id = string.match(s, "^(%d+)$")
	if id then
		return id, "numeric"
	end
	return nil, "unparsed"
end

type PropSpec = { name: string, datatype: string, kind: string?, mode: string }

local function classAssetProps(db: any, cache: { [string]: { PropSpec } }, className: string, warn: any, path: string): { PropSpec }
	local cached = cache[className]
	if cached then
		return cached
	end
	local props: { PropSpec } = {}
	local seen: { [string]: boolean } = {}
	if not db:GetClass(className) then
		warn:add(
			"UNKNOWN_CLASS",
			"class '" .. className .. "' is not in the installed reflection database; its properties were not scanned",
			path,
			{ class = className }
		)
	end
	local cname: string? = className
	while cname do
		local c = db:GetClass(cname)
		if not c then
			break
		end
		local names = {}
		for pname in c.Properties do
			table.insert(names, pname)
		end
		table.sort(names)
		for _, pname in names do
			local p = c.Properties[pname]
			if not seen[pname] then
				local numeric = NUMERIC_IDS[cname] and NUMERIC_IDS[cname][pname]
				local list = ID_LISTS[cname] and ID_LISTS[cname][pname]
				local patternKind = nil
				for _, pat in ID_PATTERNS do
					if pat.class == cname and string.match(pname, pat.pattern) then
						patternKind = pat.kind
					end
				end
				if list then
					seen[pname] = true
					table.insert(props, { name = pname, datatype = p.Datatype, kind = list, mode = "list" })
				elseif numeric or patternKind then
					seen[pname] = true
					table.insert(props, { name = pname, datatype = p.Datatype, kind = numeric or patternKind, mode = "id" })
				elseif ASSET_TYPES[p.Datatype] then
					seen[pname] = true
					table.insert(props, {
						name = pname,
						datatype = p.Datatype,
						kind = KIND_OVERRIDES[cname .. "." .. pname],
						mode = "content",
					})
				end
			end
		end
		cname = c.Superclass
	end
	cache[className] = props
	return props
end

return function(ctx: any)
	local db = roblox.getReflectionDatabase()
	local cache = {}
	local byKey: { [string]: any } = {}
	local order: { any } = {}
	local refCount = 0
	local instances = 0
	local limit = ctx.opts.limit

	-- id: parsed id or nil; uri: the raw value; form: how it was found.
	local function addRef(id: string?, uri: string, form: string, prop: PropSpec, node: any)
		local kind = prop.kind or kindByName(prop.name, prop.datatype)
		local key = if id then "id:" .. id else "uri:" .. uri
		local entry = byKey[key]
		refCount += 1
		if not entry then
			entry = {
				id = N(id),
				uri = if id then json.null else uri,
				kind = kind,
				kinds = json.array({ kind }),
				property = prop.name,
				instance_path = node.path,
				reference_count = 0,
				references = json.array(),
				references_truncated = false,
			}
			byKey[key] = entry
			table.insert(order, entry)
		elseif not table.find(entry.kinds, kind) then
			table.insert(entry.kinds, kind)
		end
		entry.reference_count += 1
		if not limit or #entry.references < limit then
			table.insert(entry.references, {
				property = prop.name,
				instance_path = node.path,
				instance_class = node.inst.ClassName,
				kind = kind,
				uri = uri,
				form = form,
			})
		else
			entry.references_truncated = true
		end
	end

	local function addUri(uri: string, prop: PropSpec, node: any)
		local id, form = parseUri(uri)
		addRef(id, uri, form, prop, node)
	end

	local function addNumber(v: any, prop: PropSpec, node: any)
		if type(v) == "number" then
			if v > 0 and v == math.floor(v) and v < 2 ^ 63 then
				addRef(string.format("%d", v), string.format("%d", v), "number_property", prop, node)
			end
		elseif type(v) == "string" then
			local s = string.gsub(v, "^%s+", "")
			s = string.gsub(s, "%s+$", "")
			if s ~= "" and s ~= "0" then
				addUri(s, prop, node)
			end
		end
	end

	walk.preorder(ctx.starts, nil, function(node)
		instances += 1
		local props = classAssetProps(db, cache, node.inst.ClassName, ctx.warn, node.path)
		for _, p in props do
			local v, ok = read.prop(node.inst, p.name, ctx.warn, node.path)
			if ok and v ~= nil then
				local t = typeof(v)
				if p.mode == "id" then
					addNumber(v, p, node)
				elseif p.mode == "list" then
					if t == "string" then
						for part in string.gmatch(v, "[^,]+") do
							local s = string.gsub(part, "^%s+", "")
							s = string.gsub(s, "%s+$", "")
							if string.match(s, "^%d+$") and tonumber(s) ~= 0 then
								addRef(s, s, "id_list", p, node)
							elseif s ~= "" then
								addRef(nil, s, "unparsed", p, node)
							end
						end
					end
				elseif t == "string" then
					if v ~= "" then
						addUri(v, p, node)
					end
				elseif t == "Content" then
					local st = v.SourceType
					local stName = if st then tostring(st.Name) else "None"
					if stName == "Uri" then
						local uri = v.Uri
						if uri and uri ~= "" then
							addUri(uri, p, node)
						end
					elseif stName == "Object" then
						addRef(nil, "<object>", "object", p, node)
					end
				elseif t == "Font" then
					local fam = v.Family
					if fam and fam ~= "" then
						addUri(fam, p, node)
					end
				else
					ctx.warn:add(
						"UNEXPECTED_VALUE_TYPE",
						string.format("%s.%s returned a %s; not scanned", node.inst.ClassName, p.name, t),
						node.path
					)
				end
			end
		end
		return
	end, ctx.cap)

	local listed = json.array()
	local byKind: { [string]: number } = {}
	local withId = 0
	local refsTruncated = false
	for _, e in order do
		byKind[e.kind] = (byKind[e.kind] or 0) + 1
		if e.id ~= json.null then
			withId += 1
		end
		if e.references_truncated then
			refsTruncated = true
		end
		if not limit or #listed < limit then
			table.insert(listed, e)
		end
	end
	local truncated = #listed < #order or refsTruncated
	if #listed < #order then
		ctx.warn:add("LIMIT_REACHED", string.format("--limit %d reached; %d of %d assets listed", limit, #listed, #order))
	end
	if refsTruncated then
		ctx.warn:add("LIMIT_REACHED", string.format("--limit %d reached; references per asset capped", limit))
	end
	local lines = {}
	for _, e in listed do
		table.insert(
			lines,
			string.format(
				"%-9s %-14s %3d ref(s)  first: %s.%s",
				e.kind,
				if e.id ~= json.null then e.id else e.uri,
				e.reference_count,
				e.instance_path,
				e.property
			)
		)
	end
	return {
		status = if #order == 0 then "empty" else "ok",
		result = {
			instances_examined = instances,
			asset_count = #order,
			asset_count_with_id = withId,
			reference_count = refCount,
			by_kind = byKind,
			truncated = truncated,
			assets = listed,
		},
		text = lines,
	}
end
