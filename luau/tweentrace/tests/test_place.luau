--!nonstrict
-- Place builder: writes a new place, the file re-opens with Lune and holds
-- exactly the kit scripts; unsafe output paths are refused.
-- Runs the real CLI when TIG_LUNE names the Lune binary.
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

local OUT = "out/_test-place.rbxl"

T.builds_new_place_and_reopens = function()
	if fs.isFile(OUT) then
		fs.removeFile(OUT)
	end
	local r = build({ OUT })
	A.truthy(r.ok, "builder succeeded: " .. tostring(r.stderr))
	A.truthy(fs.isFile(OUT), "file written")
	local game = roblox.deserializePlace(fs.readFile(OUT))
	local kit = game:GetService("ReplicatedStorage"):FindFirstChild("TweenTraceKit")
	A.truthy(kit, "kit folder")
	local rec = kit:FindFirstChild("TweenTrace")
	local scen = kit:FindFirstChild("Scenarios")
	A.eq(rec.ClassName, "ModuleScript")
	A.eq(scen.ClassName, "ModuleScript")
	A.eq(rec.Source, fs.readFile("src/TweenTrace.luau"), "recorder source")
	A.eq(scen.Source, fs.readFile("kit/Scenarios.luau"), "scenarios source")
	local core = kit:FindFirstChild("RunnerCore")
	A.eq(core.ClassName, "ModuleScript")
	A.eq(core.Source, fs.readFile("kit/RunnerCore.luau"), "runner core source")
	local sps = game:GetService("StarterPlayer"):FindFirstChildOfClass("StarterPlayerScripts")
	local runner = sps:FindFirstChild("TweenTraceRunner")
	A.eq(runner.ClassName, "LocalScript")
	A.eq(runner.Source, fs.readFile("kit/Runner.client.luau"), "runner source")
	A.eq(runner:GetAttribute("DeviceClass"), "desktop-studio")
	A.eq(runner:GetAttribute("Groups"), "all")
	A.eq(game:GetService("Players").CharacterAutoLoads, false)
	-- every script compiles as Luau
	for _, s in { rec, scen, core, runner } do
		local ok, err = pcall(luau.compile, s.Source)
		A.truthy(ok, "compiles: " .. s.Name .. " " .. tostring(err))
	end
	-- nothing but the kit: exactly these three scripts in the place
	local scripts = 0
	for _, d in game:GetDescendants() do
		if d:IsA("LuaSourceContainer") then
			scripts += 1
		end
	end
	A.eq(scripts, 4, "only the kit's scripts")
	A.eq(#game:GetService("Workspace"):GetChildren(), 0, "empty workspace")
end

T.refuses_overwrite_without_flag = function()
	if not fs.isFile(OUT) then
		A.truthy(build({ OUT }).ok)
	end
	local r = build({ OUT })
	A.eq(r.ok, false, "existing file not replaced")
	A.truthy(string.find(r.stderr, "overwrite", 1, true), "says why")
	A.truthy(build({ OUT, "--overwrite" }).ok, "--overwrite replaces it")
	fs.removeFile(OUT)
end

T.pass_sets_runner_labels = function()
	local out = "out/_test-pass.rbxl"
	if fs.isFile(out) then
		fs.removeFile(out)
	end
	for _, case in { { "emulator", "emulator", "representative" }, { "physical", "physical", "representative" }, { "desktop", "desktop-studio", "all" } } do
		local r = build({ out, "--pass", case[1], "--overwrite" })
		A.truthy(r.ok, "built pass " .. case[1] .. ": " .. tostring(r.stderr))
		local game = roblox.deserializePlace(fs.readFile(out))
		local runner = game:GetService("StarterPlayer"):FindFirstChildOfClass("StarterPlayerScripts"):FindFirstChild("TweenTraceRunner")
		A.eq(runner:GetAttribute("DeviceClass"), case[2], case[1] .. " class")
		A.eq(runner:GetAttribute("Groups"), case[3], case[1] .. " groups")
		A.eq(runner:GetAttribute("Pass"), case[1])
	end
	fs.removeFile(out)
	local bad = build({ out, "--pass", "tablet" })
	A.eq(bad.ok, false, "unknown pass refused")
	A.eq(bad.code, 2)
end

T.refuses_unsafe_paths = function()
	for _, p in { "../escape.rbxl", "out/../../x.rbxl", "/tmp/x.rbxl", "C:/x.rbxl", "out/x.rbxlx", "other/x.rbxl", "out/sub/x.rbxl", "out/x.txt" } do
		local r = build({ p })
		A.eq(r.ok, false, "refused: " .. p)
		A.eq(r.code, 2, "exit 2 for " .. p)
	end
end

-- Security fix F5: out/ as a junction (Windows) or symlink (elsewhere), and a target file that is
-- a link, are refused (exit 2) and nothing is written at the link target. Runs on a copy of the
-- package under tests/_generated (git-ignored). Ported from camera-lease's review fix 7 test.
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

local function makeDirLink(link: string, target: string, relTarget: string)
	if process.os == "windows" then
		return process.exec("cmd", { "/c", "mklink", "/J", (string.gsub(link, "/", "\\")), (string.gsub(target, "/", "\\")) })
	end
	return process.exec("ln", { "-s", relTarget, link })
end

T.refuses_out_link_and_target_link = function()
	needLune()
	if not fs.isDir(GEN) then
		fs.writeDir(GEN)
	end
	local function clearOut()
		for _, f in { "/out/real.rbxl", "/out/sub" } do
			if fs.isFile(PKG .. f) then
				fs.removeFile(PKG .. f)
			end
		end
		if fs.metadata(PKG .. "/out/sub").exists then
			removeLink(PKG .. "/out/sub")
		end
		if fs.metadata(PKG .. "/out").exists then
			removeLink(PKG .. "/out") -- a junction, or the (now empty) real folder
		end
	end
	clearOut()
	if fs.isFile(TARGET .. "/linked.rbxl") then
		fs.removeFile(TARGET .. "/linked.rbxl") -- left by an earlier failing run
	end
	A.truthy(not (fs.metadata(PKG .. "/out").exists), "clean start")
	for _, d in { PKG, PKG .. "/src", PKG .. "/kit", TARGET } do
		if not fs.isDir(d) then
			fs.writeDir(d)
		end
	end
	for _, f in { "src/TweenTrace.luau", "kit/Scenarios.luau", "kit/RunnerCore.luau", "kit/Runner.client.luau", "kit/build_place.luau" } do
		fs.writeFile(PKG .. "/" .. f, fs.readFile(f))
	end
	local made = makeDirLink(PKG .. "/out", TARGET, "../link_target")
	A.truthy(made.ok, "could create the test link: " .. tostring(made.stderr))
	local ok, err = pcall(function()
		local r = process.exec(LUNE, { "run", "kit/build_place.luau", "out/linked.rbxl" }, { cwd = PKG })
		A.eq(r.code, 2, "out/ link refused with exit 2 (" .. r.stdout .. r.stderr .. ")")
		A.truthy(string.find(r.stderr, "symlink or junction", 1, true), "message: " .. r.stderr)
		A.truthy(not (fs.isFile(TARGET .. "/linked.rbxl")), "nothing written through the link")
		-- control: the same copy builds when out/ is a real folder
		removeLink(PKG .. "/out")
		local r2 = process.exec(LUNE, { "run", "kit/build_place.luau", "out/real.rbxl" }, { cwd = PKG })
		A.eq(r2.code, 0, "real out/ builds: " .. r2.stderr)
		-- the target itself a link (a directory junction named like the place file)
		local m2 = makeDirLink(PKG .. "/out/sub.rbxl", TARGET, "../" .. TARGET:match("[^/]+$"))
		if m2.ok then
			local r3 = process.exec(LUNE, { "run", "kit/build_place.luau", "out/sub.rbxl", "--overwrite" }, { cwd = PKG })
			A.eq(r3.code, 2, "target link refused (" .. r3.stdout .. r3.stderr .. ")")
			removeLink(PKG .. "/out/sub.rbxl")
		end
	end)
	clearOut()
	if not ok then
		error(err, 0)
	end
end

return T
