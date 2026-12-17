--!nonstrict
--[[
Writes a NEW blank Roblox place file that contains only the TweenTrace kit.

Usage (from luau/tweentrace):
  lune run kit/build_place.luau out/tweentrace-feasibility.rbxl [--pass desktop|emulator|physical] [--overwrite]

Safety:
  * the output must be a relative path under out/ ending in .rbxl, with no
    ".." segment; anything else is refused;
  * an existing output file is never replaced without --overwrite;
  * out/ or the target being a symlink or junction is refused (exit 2), wherever
    it points (security fix F5, ported from camera-lease's refuseLink): fsutil
    reparsepoint query on Windows, test -L elsewhere; if the check cannot run,
    the build is refused;
  * no place file is ever read: the place is built from an empty DataModel.
]]
local fs = require("@lune/fs")
local process = require("@lune/process")
local roblox = require("@lune/roblox")
local stdio = require("@lune/stdio")

local Instance = roblox.Instance

local SOURCES = {
	recorder = "src/TweenTrace.luau",
	scenarios = "kit/Scenarios.luau",
	runnerCore = "kit/RunnerCore.luau",
	runner = "kit/Runner.client.luau",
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
	if not string.match(p, "^out/[^/]+%.rbxl$") then
		return "output must be out/<name>.rbxl"
	end
	return nil
end

-- --pass sets the runner's labels so nothing has to be changed in Studio:
--   desktop  -> DeviceClass desktop-studio, all groups
--   emulator -> DeviceClass emulator, representative set
--   physical -> DeviceClass physical, representative set
local PASSES = {
	desktop = { class = "desktop-studio", groups = "all" },
	emulator = { class = "emulator", groups = "representative" },
	physical = { class = "physical", groups = "representative" },
}
local outPath, overwrite, passName = nil, false, "desktop"
local args = process.args
local i = 1
while i <= #args do
	local a = args[i]
	if a == "--overwrite" then
		overwrite = true
	elseif a == "--pass" then
		i += 1
		passName = args[i]
		if passName == nil or PASSES[passName] == nil then
			fail("--pass must be desktop, emulator or physical", 2)
		end
	elseif outPath == nil then
		outPath = a
	else
		fail("unexpected argument: " .. a, 2)
	end
	i += 1
end
local pass = PASSES[passName]
if outPath == nil then
	fail("usage: lune run kit/build_place.luau out/<name>.rbxl [--pass desktop|emulator|physical] [--overwrite]", 2)
end
local bad = checkOutPath(outPath :: string)
if bad then
	fail(bad, 2)
end
local target = string.gsub(outPath :: string, "\\", "/")

local src = {}
for key, path in SOURCES do
	if not fs.isFile(path) then
		fail("missing " .. path .. " (run from luau/tweentrace)", 2)
	end
	src[key] = fs.readFile(path)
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

-- no character: nothing spawns, falls or respawns during measurements
game:GetService("Players").CharacterAutoLoads = false

local kit = Instance.new("Folder")
kit.Name = "TweenTraceKit"
kit:SetAttribute("KitVersion", "0.0.0")
kit:SetAttribute("BuiltBy", "luau/tweentrace/kit/build_place.luau")
kit.Parent = game:GetService("ReplicatedStorage")

local recorder = Instance.new("ModuleScript")
recorder.Name = "TweenTrace"
recorder.Source = src.recorder
recorder.Parent = kit

local scenarios = Instance.new("ModuleScript")
scenarios.Name = "Scenarios"
scenarios.Source = src.scenarios
scenarios.Parent = kit

local runnerCore = Instance.new("ModuleScript")
runnerCore.Name = "RunnerCore"
runnerCore.Source = src.runnerCore
runnerCore.Parent = kit

local starterPlayer = game:GetService("StarterPlayer")
local sps = starterPlayer:FindFirstChildOfClass("StarterPlayerScripts")
if sps == nil then
	sps = Instance.new("StarterPlayerScripts")
	sps.Parent = starterPlayer
end
local runner = Instance.new("LocalScript")
runner.Name = "TweenTraceRunner"
runner.Source = src.runner
runner:SetAttribute("DeviceClass", pass.class)
runner:SetAttribute("Groups", pass.groups)
runner:SetAttribute("Pass", passName)
runner:SetAttribute("AutoRun", true)
runner:SetAttribute("ChunkPause", 100)
-- main sampler unchanged, plus the engine game clock and probe reads (RunnerCore.SAMPLING_MODES)
runner:SetAttribute("SamplingMode", "render_last+probes")
runner.Parent = sps

local bytes = roblox.serializePlace(game)
fs.writeFile(target, bytes)
print(string.format("build_place: pass %s (DeviceClass=%s, Groups=%s)", passName, pass.class, pass.groups))
print(string.format("build_place: wrote %s (%d bytes): ReplicatedStorage.TweenTraceKit {TweenTrace, Scenarios, RunnerCore}, StarterPlayerScripts.TweenTraceRunner", target, #bytes))
