--!nonstrict
--[[
Writes a NEW Roblox place file that contains only the motion-specs Studio
check kit.

Usage (from luau/motion-specs):
  lune run kit/build_place.luau out/motion-specs-kit.rbxl [--overwrite]

Safety:
  * the output must be a relative path out/<name>.rbxl, with no ".." segment;
    anything else is refused;
  * an existing file is never replaced without --overwrite;
  * out/ and the target must not be a symlink or junction (any link is
    refused, wherever it points). Checked with `fsutil reparsepoint query` on
    Windows (name-surrogate tags: symlinks and junctions) and `test -L`
    elsewhere; if the check cannot run, the build is refused;
  * no place file is read: the place is built from an empty DataModel;
  * kit/MotionTokens.luau must have been compiled from the current
    kit/kit.motion.json (its "source sha256" header must match), so the place
    never carries stale motions.

Contents:
  Workspace: KitFloor (anchored Part), KitSpawn (SpawnLocation), so the
    character stands still while the cases run
  ReplicatedStorage.MotionSpecsKit: Motion, MotionTokens, RunnerCore (ModuleScripts)
  StarterPlayer.StarterPlayerScripts.MotionSpecsKitRunner (LocalScript)
No server script, no RemoteEvent: everything runs on the client.
]]
local fs = require("@lune/fs")
local process = require("@lune/process")
local roblox = require("@lune/roblox")
local serde = require("@lune/serde")
local stdio = require("@lune/stdio")

local Instance = roblox.Instance
local Vector3 = roblox.Vector3
local CFrame = roblox.CFrame

local KIT_VERSION = "0.1.0"

local SOURCES = {
	{ key = "motion", path = "src/Motion.luau" },
	{ key = "tokens", path = "kit/MotionTokens.luau" },
	{ key = "spec", path = "kit/kit.motion.json" },
	{ key = "core", path = "kit/RunnerCore.luau" },
	{ key = "runner", path = "kit/Runner.client.luau" },
}

local function fail(msg: string, code: number)
	stdio.ewrite("build_place: " .. msg .. "\n")
	process.exit(code)
end

local function checkOutPath(path: string): string?
	if string.find(path, "\0", 1, true) then
		return "NUL byte in path"
	end
	local p = string.gsub(path, "\\", "/")
	if string.match(p, "^%a:") or string.sub(p, 1, 1) == "/" then
		return "absolute paths are refused"
	end
	for seg in string.gmatch(p, "[^/]+") do
		if seg == ".." then
			return "'..' segments are refused"
		end
	end
	if not string.match(p, "^out/[%w%._%-]+%.rbxl$") then
		return "output must be out/<name>.rbxl"
	end
	return nil
end

local outPath, overwrite = nil, false
for _, a in process.args do
	if a == "--overwrite" then
		overwrite = true
	elseif outPath == nil then
		outPath = a
	else
		fail("unexpected argument: " .. a, 2)
	end
end
if outPath == nil then
	fail("usage: lune run kit/build_place.luau out/<name>.rbxl [--overwrite]", 2)
end
local bad = checkOutPath(outPath :: string)
if bad then
	fail(bad, 2)
end
local target = string.gsub(outPath :: string, "\\", "/")

local src = {}
for _, s in SOURCES do
	if not fs.isFile(s.path) then
		fail("missing " .. s.path .. " (run from luau/motion-specs)", 2)
	end
	src[s.key] = fs.readFile(s.path)
end

-- stale-token guard: MotionTokens.luau names the sha256 of the spec it came from
local header = string.match(src.tokens, "%-%- source sha256: (%x+)")
local specSha = serde.hash("sha256", src.spec)
if header == nil then
	fail("kit/MotionTokens.luau has no 'source sha256' header; compile it with tig-motion", 2)
elseif string.lower(header) ~= string.lower(specSha) then
	fail(
		"kit/MotionTokens.luau is stale (compiled from "
			.. header
			.. ", kit/kit.motion.json is "
			.. specSha
			.. "); run: tig-motion compile kit/kit.motion.json --out kit --overwrite",
		2
	)
end

-- Returns true (a link), false (not a link) or nil, reason (cannot tell).
local function isLink(path: string): (boolean?, string?)
	if process.os == "windows" then
		local winPath = string.gsub(path, "/", "\\")
		local ok, r = pcall(process.exec, "fsutil", { "reparsepoint", "query", winPath })
		if not ok then
			return nil, "fsutil could not run: " .. tostring(r)
		end
		if r.ok then
			local tag = string.match(r.stdout, "0x(%x%x%x%x%x%x%x%x)")
			local n = tag and tonumber(tag, 16)
			if n == nil then
				return true, "reparse point with an unreadable tag"
			end
			-- name-surrogate bit: symbolic links and junctions (mount points)
			return bit32.band(n, 0x20000000) ~= 0, nil
		end
		if string.find(r.stdout .. r.stderr, "4390", 1, true) then
			return false, nil -- "not a reparse point"
		end
		return nil, "fsutil: " .. (r.stderr ~= "" and r.stderr or r.stdout)
	end
	local ok, r = pcall(process.exec, "sh", { "-c", 'test -L "$1"', "sh", path })
	if not ok then
		return nil, "sh could not run: " .. tostring(r)
	end
	return r.ok, nil
end

local function refuseLink(path: string)
	local link, why = isLink(path)
	if link == nil then
		fail("cannot check whether " .. path .. " is a link (" .. tostring(why) .. "); refusing to write", 2)
	elseif link then
		fail(path .. " is a symlink or junction; refusing to write through it", 2)
	end
end

if fs.metadata("out").exists then
	refuseLink("out")
end
if fs.metadata(target).exists then
	refuseLink(target)
end

if fs.isFile(target) and not overwrite then
	fail(target .. " exists; pass --overwrite to replace this generated file", 2)
end
if not fs.isDir("out") then
	fs.writeDir("out")
end

local game = Instance.new("DataModel")
local workspace = game:GetService("Workspace")

local floor = Instance.new("Part")
floor.Name = "KitFloor"
floor.Anchored = true
floor.Size = Vector3.new(64, 2, 64)
floor.CFrame = CFrame.new(0, -1, 0)
floor.Parent = workspace

local spawn = Instance.new("SpawnLocation")
spawn.Name = "KitSpawn"
spawn.Anchored = true
spawn.Size = Vector3.new(6, 1, 6)
spawn.CFrame = CFrame.new(0, 0.5, 0)
spawn.Parent = workspace

local kit = Instance.new("Folder")
kit.Name = "MotionSpecsKit"
kit:SetAttribute("KitVersion", KIT_VERSION)
kit:SetAttribute("BuiltBy", "luau/motion-specs/kit/build_place.luau")
kit:SetAttribute("SpecSha256", specSha)
kit.Parent = game:GetService("ReplicatedStorage")

local function module(name: string, source: string)
	local m = Instance.new("ModuleScript")
	m.Name = name
	m.Source = source
	m.Parent = kit
	return m
end
module("Motion", src.motion)
module("MotionTokens", src.tokens)
module("RunnerCore", src.core)

local starterPlayer = game:GetService("StarterPlayer")
local sps = starterPlayer:FindFirstChildOfClass("StarterPlayerScripts")
if sps == nil then
	sps = Instance.new("StarterPlayerScripts")
	sps.Parent = starterPlayer
end
local runner = Instance.new("LocalScript")
runner.Name = "MotionSpecsKitRunner"
runner.Source = src.runner
runner:SetAttribute("AutoRun", true)
runner:SetAttribute("Cases", "all")
runner:SetAttribute("StartDelay", 2)
runner.Parent = sps

local bytes = roblox.serializePlace(game)
fs.writeFile(target, bytes)
print(string.format(
	"build_place: wrote %s (%d bytes, sha256 %s): ReplicatedStorage.MotionSpecsKit {Motion, MotionTokens, RunnerCore}, StarterPlayerScripts.MotionSpecsKitRunner",
	target,
	#bytes,
	serde.hash("sha256", bytes)
))
