--!strict
-- Generates tests/_generated/perf_50k.rbxl (and .rbxlx; perf_<N>.* for other N): 50,000 BaseParts
-- (rotated Parts, MeshParts with asset ids, unions) in 500 models of 100,
-- plus scripts, sounds, decals, lights, emitters and a GUI.
-- lune run lune/roblox-inspector/tests/perf/gen_perf.luau [parts]

local process = require("@lune/process")
local roblox = require("@lune/roblox")
local lib = require("../lib")

local N = tonumber(process.args[1]) or 50000
local PER_MODEL = 100

local dm, ws = lib.newPlace()
local made = 0
local m = 0
while made < N do
	m += 1
	local model = roblox.Instance.new("Model")
	model.Name = "Block" .. m
	for i = 1, PER_MODEL do
		if made >= N then
			break
		end
		made += 1
		local class = if made % 10 == 0 then "MeshPart" elseif made % 97 == 0 then "UnionOperation" else "Part"
		local p = roblox.Instance.new(class)
		p.Name = "P" .. i
		p.Anchored = true
		p.Size = roblox.Vector3.new(1 + made % 7, 1 + made % 5, 1 + made % 3)
		p.CFrame = roblox.CFrame.new(made % 1000, (made // 1000) * 2, m) * roblox.CFrame.Angles(made * 0.01, made * 0.02, made * 0.03)
		if class == "MeshPart" then
			p.MeshId = "rbxassetid://" .. (10000 + made % 300)
			p.TextureID = "rbxassetid://" .. (20000 + made % 200)
		end
		if made % 500 == 0 then
			local d = roblox.Instance.new("Decal")
			d.Texture = "http://www.roblox.com/asset/?id=" .. (30000 + made % 50)
			d.Parent = p
			local s = roblox.Instance.new("Sound")
			s.SoundId = "rbxassetid://" .. (40000 + made % 20)
			s.Parent = p
			local l = roblox.Instance.new("PointLight")
			l.Parent = p
			local e = roblox.Instance.new("ParticleEmitter")
			e.Parent = p
			local sc = roblox.Instance.new("Script")
			sc.Source = string.rep("-- filler line\n", 20)
			sc.Parent = p
		end
		p.Parent = model
	end
	model.Parent = ws
end
local sg = roblox.Instance.new("ScreenGui")
sg.Name = "Hud"
sg.Parent = dm:GetService("StarterGui")
for i = 1, 50 do
	local f = roblox.Instance.new("Frame")
	f.Name = "F" .. i
	f.Parent = sg
end
lib.writePlace(lib.gen(if N == 50000 then "perf_50k.rbxl" else "perf_" .. N .. ".rbxl"), dm)
lib.writePlace(lib.gen(if N == 50000 then "perf_50k.rbxlx" else "perf_" .. N .. ".rbxlx"), dm)
print(string.format("wrote %d parts in %d models", made, m))
