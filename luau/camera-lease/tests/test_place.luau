--!nonstrict
-- Place builder: writes a new place that re-opens with Lune and holds exactly
-- the kit; unsafe output paths and silent overwrites are refused.
-- Runs the real builder CLI through the Lune binary named by TIG_LUNE.
local fs = require("@lune/fs")
local process = require("@lune/process")
local roblox = require("@lune/roblox")
local luau = require("@lune/luau")
local A = require("./_assert")

local T = {}

local LUNE = process.env.TIG_LUNE

local function needLune()
	if not LUNE or LUNE == "" then
		A.skip("TIG_LUNE is not set: the place-builder tests need the Lune binary path (set TIG_LUNE to run them)")
	end
end

local function build(args)
	needLune()
	local full = { "run", "kit/build_place.luau" }
	for _, a in args do
		table.insert(full, a)
	end
	return process.exec(LUNE, full)
end

local OUT = "out/_test-camera-lease-kit.rbxl"

T.builds_new_place_and_reopens = function()
	if fs.isFile(OUT) then
		fs.removeFile(OUT)
	end
	local r = build({ OUT })
	A.truthy(r.ok, "builder succeeded: " .. tostring(r.stderr))
	A.truthy(fs.isFile(OUT), "file written")
	local game = roblox.deserializePlace(fs.readFile(OUT))
	local kit = game:GetService("ReplicatedStorage"):FindFirstChild("CameraLeaseKit")
	A.truthy(kit, "kit folder")
	local expected = {
		{ kit, "CameraLease", "ModuleScript", "src/CameraLease.luau" },
		{ kit, "RobloxAdapter", "ModuleScript", "src/RobloxAdapter.luau" },
		{ kit, "RunnerCore", "ModuleScript", "kit/RunnerCore.luau" },
		{ game:GetService("ServerScriptService"), "CameraLeaseKitServer", "Script", "kit/Respawn.server.luau" },
	}
	local sps = game:GetService("StarterPlayer"):FindFirstChildOfClass("StarterPlayerScripts")
	A.truthy(sps, "StarterPlayerScripts")
	table.insert(expected, { sps, "CameraLeaseKitRunner", "LocalScript", "kit/Runner.client.luau" })
	for _, e in expected do
		local inst = e[1]:FindFirstChild(e[2])
		A.truthy(inst, e[2] .. " present")
		A.eq(inst.ClassName, e[3], e[2] .. " class")
		A.eq(inst.Source, fs.readFile(e[4]), e[2] .. " source matches " .. e[4])
		local ok, err = pcall(luau.compile, inst.Source)
		A.truthy(ok, "compiles: " .. e[2] .. " " .. tostring(err))
	end
	local remote = kit:FindFirstChild("CameraLeaseKitRespawn")
	A.truthy(remote and remote.ClassName == "RemoteEvent", "respawn RemoteEvent")
	local runner = sps:FindFirstChild("CameraLeaseKitRunner")
	A.eq(runner:GetAttribute("AutoRun"), true)
	A.eq(runner:GetAttribute("Cases"), "all")
	A.truthy(game:GetService("Workspace"):FindFirstChild("KitSpawn"), "spawn location")
	A.truthy(game:GetService("Workspace"):FindFirstChild("KitFloor"), "floor")
	-- nothing but the kit: exactly these five scripts in the place
	local scripts = 0
	for _, d in game:GetDescendants() do
		if d:IsA("LuaSourceContainer") then
			scripts += 1
		end
	end
	A.eq(scripts, 5, "script count")
	fs.removeFile(OUT)
end

T.refuses_unsafe_paths = function()
	local bad = {
		"C:/temp/kit.rbxl",
		"/tmp/kit.rbxl",
		"out/../kit.rbxl",
		"../out/kit.rbxl",
		"kit.rbxl",
		"out/kit.rbxlx",
		"out/sub/kit.rbxl",
	}
	for _, p in bad do
		local r = build({ p })
		A.eq(r.ok, false, "refused: " .. p)
		A.eq(r.code, 2, "exit 2 for " .. p)
	end
	local r = build({})
	A.eq(r.code, 2, "missing argument")
end

T.refuses_overwrite_without_flag = function()
	if fs.isFile(OUT) then
		fs.removeFile(OUT)
	end
	A.truthy(build({ OUT }).ok, "first build")
	local first = fs.readFile(OUT)
	local r = build({ OUT })
	A.eq(r.code, 2, "second build without --overwrite refused")
	A.truthy(string.find(r.stderr, "--overwrite", 1, true), "message names the flag")
	A.eq(fs.readFile(OUT), first, "file untouched")
	A.truthy(build({ OUT, "--overwrite" }).ok, "--overwrite replaces")
	fs.removeFile(OUT)
end

-- Review fix 7: out/ as a junction (Windows) or symlink (elsewhere) pointing
-- outside the package is refused, and nothing is written at the link target.
-- Runs on a copy of the package under tests/_generated (git-ignored).
local GEN = "tests/_generated"
local PKG = GEN .. "/pkg_link"
local TARGET = GEN .. "/link_target"

local function removeLink(path: string)
	if process.os == "windows" then
		-- rmdir on a junction removes the link only, never the target's files
		process.exec("cmd", { "/c", "rmdir", (string.gsub(path, "/", "\\")) })
	else
		process.exec("rm", { path })
	end
end

T.refuses_out_link_outside_package = function()
	needLune()
	if not fs.isDir(GEN) then
		fs.writeDir(GEN)
	end
	local function clearOut()
		if fs.isFile(PKG .. "/out/real.rbxl") then
			fs.removeFile(PKG .. "/out/real.rbxl")
		end
		if fs.metadata(PKG .. "/out").exists then
			removeLink(PKG .. "/out") -- a junction, or the (now empty) real folder
		end
	end
	clearOut()
	if fs.isFile(TARGET .. "/linked.rbxl") then
		fs.removeFile(TARGET .. "/linked.rbxl") -- left by an earlier failing run
	end
	A.falsy(fs.metadata(PKG .. "/out").exists, "clean start")
	for _, d in { PKG, PKG .. "/src", PKG .. "/kit", TARGET } do
		if not fs.isDir(d) then
			fs.writeDir(d)
		end
	end
	for _, f in { "src/CameraLease.luau", "src/RobloxAdapter.luau", "kit/RunnerCore.luau", "kit/Runner.client.luau", "kit/Respawn.server.luau", "kit/build_place.luau" } do
		fs.writeFile(PKG .. "/" .. f, fs.readFile(f))
	end
	local made
	if process.os == "windows" then
		made = process.exec("cmd", { "/c", "mklink", "/J", (string.gsub(PKG .. "/out", "/", "\\")), (string.gsub(TARGET, "/", "\\")) })
	else
		made = process.exec("ln", { "-s", "../link_target", PKG .. "/out" })
	end
	A.truthy(made.ok, "could create the test link: " .. tostring(made.stderr))
	local ok, err = pcall(function()
		local r = process.exec(LUNE, { "run", "kit/build_place.luau", "out/linked.rbxl" }, { cwd = PKG })
		A.eq(r.code, 2, "refused with exit 2 (" .. r.stdout .. r.stderr .. ")")
		A.truthy(string.find(r.stderr, "symlink or junction", 1, true), "message: " .. r.stderr)
		A.falsy(fs.isFile(TARGET .. "/linked.rbxl"), "nothing written through the link")
		-- control: the same copy builds when out/ is a real folder
		removeLink(PKG .. "/out")
		local r2 = process.exec(LUNE, { "run", "kit/build_place.luau", "out/real.rbxl" }, { cwd = PKG })
		A.eq(r2.code, 0, "real out/ builds: " .. r2.stderr)
	end)
	clearOut()
	if not ok then
		error(err, 0)
	end
end

return T
