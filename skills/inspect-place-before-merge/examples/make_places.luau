--!nonstrict
-- Writes small generated places for the dry run: base.rbxl, head.rbxl and empty.rbxl.
-- head = base + a row of 40 parts far along X (bounds grow), 3 sparkle ParticleEmitters, a new
-- decal with asset id 9990001 (not on the allow list) and one unanchored top-level part.
-- empty.rbxl has a Workspace and no parts (its bounds size is null).
-- Ground truth for the dry run is these numbers. Usage: lune run make_places.luau <out-dir>
local fs = require("@lune/fs")
local process = require("@lune/process")
local roblox = require("@lune/roblox")

local outDir = process.args[1]
assert(outDir, "usage: lune run make_places.luau <out-dir>")

local function part(name, pos, parent, anchored)
	local p = roblox.Instance.new("Part")
	p.Name = name
	p.Size = roblox.Vector3.new(4, 1, 4)
	p.CFrame = roblox.CFrame.new(pos)
	p.Anchored = anchored ~= false
	p.Parent = parent
	return p
end

local function base()
	local game = roblox.Instance.new("DataModel")
	local ws = game:GetService("Workspace")
	local lobby = roblox.Instance.new("Model")
	lobby.Name = "Lobby"
	lobby.Parent = ws
	for i = 1, 10 do
		part("Floor" .. i, roblox.Vector3.new(i * 4, 0, 0), lobby)
	end
	local d = roblox.Instance.new("Decal")
	d.Texture = "rbxassetid://1110001"
	d.Parent = lobby:FindFirstChild("Floor1")
	local s = roblox.Instance.new("Sound")
	s.Name = "DoorCreak"
	s.SoundId = "rbxassetid://1110002"
	s.Parent = ws
	return game, ws
end

local g1 = base()
fs.writeFile(outDir .. "/base.rbxl", roblox.serializePlace(g1))

local g2, ws2 = base()
local road = roblox.Instance.new("Model")
road.Name = "NewRoad"
road.Parent = ws2
for i = 1, 40 do
	part("Road" .. i, roblox.Vector3.new(100 + i * 4, 0, 0), road)
end
for i = 1, 3 do
	local e = roblox.Instance.new("ParticleEmitter")
	e.Name = "Sparkle" .. i
	e.Parent = road:FindFirstChild("Road" .. i)
end
local sign = roblox.Instance.new("Decal")
sign.Texture = "rbxassetid://9990001"
sign.Parent = road:FindFirstChild("Road1")
part("LooseCrate", roblox.Vector3.new(0, 10, 0), ws2, false)
fs.writeFile(outDir .. "/head.rbxl", roblox.serializePlace(g2))
local g3 = roblox.Instance.new("DataModel")
g3:GetService("Workspace")
fs.writeFile(outDir .. "/empty.rbxl", roblox.serializePlace(g3))
print("wrote base.rbxl, head.rbxl and empty.rbxl")
