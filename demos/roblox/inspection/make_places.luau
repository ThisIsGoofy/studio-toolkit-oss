--!nonstrict
-- Builds two versions of a small, original "Picnic Park" place with Lune (no Studio, no existing place):
--   base.rbxl  : a grass baseplate, trees, benches, a pond, a welcome sign (decal) and a bird chirp
--                sound effect (made-up asset ids, never downloaded);
--   head.rbxl  : the same park "after a merge": + a BlockCastle model of 30,000 small parts (heavy),
--                + a flag decal whose id is on the allow list, + a poster with an asset id nobody
--                expected, + a LostBalloon part far outside the map.
-- It also writes manifest.json: the ground truth the demo checks the inspector against.
-- Usage: lune run make_places.luau <out-dir>
local fs = require("@lune/fs")
local process = require("@lune/process")
local roblox = require("@lune/roblox")
local serde = require("@lune/serde")

local outDir = process.args[1]
assert(outDir, "usage: lune run make_places.luau <out-dir>")

local V3, CF, C3 = roblox.Vector3, roblox.CFrame, roblox.Color3

local IDS = {
	sign = "1000000001", -- welcome sign texture (base)
	chirp = "1000000002", -- bird chirp sound effect (base)
	flag = "1000000101", -- castle flag texture (head, intended: on the allow list)
	poster = "1000000123", -- poster texture (head, NOT expected)
}
local CASTLE = { x = 50, y = 30, z = 20 } -- 50 x 30 x 20 = 30,000 one-stud blocks
local BALLOON = { 4000, 60, -3000 }

local parts = 0
local function part(name, size, pos, parent, color)
	local p = roblox.Instance.new("Part")
	p.Name = name
	p.Size = V3.new(size[1], size[2], size[3])
	p.CFrame = CF.new(pos[1], pos[2], pos[3])
	p.Anchored = true
	if color then
		p.Color = C3.fromRGB(color[1], color[2], color[3])
	end
	p.Parent = parent
	parts += 1
	return p
end

local function model(name, parent)
	local m = roblox.Instance.new("Model")
	m.Name = name
	m.Parent = parent
	return m
end

local function decal(id, parent)
	local d = roblox.Instance.new("Decal")
	d.Texture = "rbxassetid://" .. id
	d.Parent = parent
	return d
end

local function park()
	parts = 0
	local game = roblox.Instance.new("DataModel")
	local ws = game:GetService("Workspace")
	part("Grass", { 256, 1, 256 }, { 0, -0.5, 0 }, ws, { 106, 170, 80 })
	local trees = model("Trees", ws)
	local spots = { { -90, -80 }, { -60, 70 }, { -20, -100 }, { 30, 95 }, { 85, -85 }, { 100, 40 } }
	for i, s in spots do
		local t = model("Tree" .. i, trees)
		part("Trunk", { 2, 10, 2 }, { s[1], 5, s[2] }, t, { 120, 85, 60 })
		part("Leaves", { 10, 8, 10 }, { s[1], 13, s[2] }, t, { 60, 140, 70 })
	end
	local benches = model("Benches", ws)
	for i = 1, 4 do
		part("Bench" .. i, { 6, 1, 2 }, { -40 + i * 16, 1, 30 }, benches, { 160, 110, 70 })
	end
	part("Pond", { 40, 0.4, 30 }, { -70, 0.2, 10 }, ws, { 90, 160, 220 })
	local sign = part("WelcomeSign", { 8, 5, 0.5 }, { 0, 3, 60 }, ws, { 240, 230, 200 })
	decal(IDS.sign, sign)
	local s = roblox.Instance.new("Sound")
	s.Name = "BirdChirp"
	s.SoundId = "rbxassetid://" .. IDS.chirp
	s.Parent = ws
	return game, ws
end

local base = park()
local baseParts = parts
fs.writeFile(outDir .. "/base.rbxl", roblox.serializePlace(base))

local head, ws = park()
local castle = model("BlockCastle", ws)
for ix = 0, CASTLE.x - 1 do
	for iy = 0, CASTLE.y - 1 do
		for iz = 0, CASTLE.z - 1 do
			part("Block", { 1, 1, 1 }, { 40.5 + ix, 0.5 + iy, 50.5 + iz }, castle)
		end
	end
end
local castleParts = CASTLE.x * CASTLE.y * CASTLE.z
local pole = castle:GetChildren()[1]
decal(IDS.flag, pole)
local poster = part("MysteryPoster", { 4, 6, 0.3 }, { -10, 3, -20 }, ws, { 250, 250, 250 })
decal(IDS.poster, poster)
part("LostBalloon", { 3, 4, 3 }, BALLOON, ws, { 230, 80, 90 })
fs.writeFile(outDir .. "/head.rbxl", roblox.serializePlace(head))

local manifest = {
	base_parts = baseParts,
	head_parts = parts,
	castle_parts = castleParts,
	castle_path = "Workspace.BlockCastle",
	balloon_path = "Workspace.LostBalloon",
	balloon_position = BALLOON,
	base_asset_ids = { IDS.sign, IDS.chirp },
	head_asset_ids = { IDS.sign, IDS.chirp, IDS.flag, IDS.poster },
	allowed_new_ids = { IDS.flag },
	unexpected_ids = { IDS.poster },
	map_half_size = 128,
}
fs.writeFile(outDir .. "/manifest.json", serde.encode("json", manifest, true))
print(string.format("wrote base.rbxl (%d parts), head.rbxl (%d parts), manifest.json", baseParts, parts))
