--!nonstrict
-- Place builder: writes a new place that re-opens with Lune and holds exactly
-- the kit; unsafe output paths, silent overwrites, links for out/ or the
-- target, and stale MotionTokens are refused. Runs the real builder CLI
-- through the Lune binary named by TIG_LUNE.
local fs = require("@lune/fs")
local process = require("@lune/process")
local roblox = require("@lune/roblox")
local luau = require("@lune/luau")
local serde = require("@lune/serde")
local A = require("./_assert")

local T = {}

local LUNE = process.env.TIG_LUNE

local function needLune()
	if not LUNE or LUNE == "" then
		A.skip("TIG_LUNE is not set: the place-builder tests need the Lune binary path (set TIG_LUNE to run them)")
	end
end

local function build(args, cwd: string?)
	needLune()
	local full = { "run", "kit/build_place.luau" }
	for _, a in args do
		table.insert(full, a)
	end
	return process.exec(LUNE, full, { cwd = cwd })
end

local OUT = "out/_test-motion-specs-kit.rbxl"

local KIT_FILES = { "src/Motion.luau", "kit/MotionTokens.luau", "kit/kit.motion.json", "kit/RunnerCore.luau", "kit/Runner.client.luau", "kit/build_place.luau" }

-- a scratch copy of the package under out/_gen (out/ is git-ignored)
local GEN = "out/_gen"

local function ensureDir(d: string)
	if not fs.isDir(d) then
		fs.writeDir(d)
	end
end

local function copyPackage(pkg: string)
	ensureDir("out")
	ensureDir(GEN)
	for _, d in { pkg, pkg .. "/src", pkg .. "/kit" } do
		ensureDir(d)
	end
	for _, f in KIT_FILES do
		fs.writeFile(pkg .. "/" .. f, fs.readFile(f))
	end
end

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

T.builds_new_place_and_reopens = function()
	if fs.isFile(OUT) then
		fs.removeFile(OUT)
	end
	local r = build({ OUT })
	A.truthy(r.ok, "builder succeeded: " .. tostring(r.stderr))
	A.truthy(fs.isFile(OUT), "file written")
	local bytes = fs.readFile(OUT)
	A.truthy(string.find(r.stdout, serde.hash("sha256", bytes), 1, true), "stdout names the file's sha256")
	local game = roblox.deserializePlace(bytes)
	local kit = game:GetService("ReplicatedStorage"):FindFirstChild("MotionSpecsKit")
	A.truthy(kit, "kit folder")
	A.eq(kit:GetAttribute("SpecSha256"), serde.hash("sha256", fs.readFile("kit/kit.motion.json")))
	local sps = game:GetService("StarterPlayer"):FindFirstChildOfClass("StarterPlayerScripts")
	A.truthy(sps, "StarterPlayerScripts")
	local expected = {
		{ kit, "Motion", "ModuleScript", "src/Motion.luau" },
		{ kit, "MotionTokens", "ModuleScript", "kit/MotionTokens.luau" },
		{ kit, "RunnerCore", "ModuleScript", "kit/RunnerCore.luau" },
		{ sps, "MotionSpecsKitRunner", "LocalScript", "kit/Runner.client.luau" },
	}
	for _, e in expected do
		local inst = e[1]:FindFirstChild(e[2])
		A.truthy(inst, e[2] .. " present")
		A.eq(inst.ClassName, e[3], e[2] .. " class")
		A.eq(inst.Source, fs.readFile(e[4]), e[2] .. " source matches " .. e[4])
		local ok, err = pcall(luau.compile, inst.Source)
		A.truthy(ok, "compiles: " .. e[2] .. " " .. tostring(err))
	end
	local runner = sps:FindFirstChild("MotionSpecsKitRunner")
	A.eq(runner:GetAttribute("AutoRun"), true)
	A.eq(runner:GetAttribute("Cases"), "all")
	A.truthy(game:GetService("Workspace"):FindFirstChild("KitSpawn"), "spawn location")
	-- nothing but the kit: exactly four scripts, no server script, no remotes
	local scripts = 0
	for _, d in game:GetDescendants() do
		if d:IsA("LuaSourceContainer") then
			scripts += 1
		end
		A.truthy(not d:IsA("RemoteEvent") and not d:IsA("RemoteFunction") and not d:IsA("Sound"), "no remotes or sounds: " .. d:GetFullName())
	end
	A.eq(scripts, 4, "script count")
	fs.removeFile(OUT)
end

-- The kit must stay client-only and offline: no services or calls the owner's
-- rules or the brief exclude.
T.kit_sources_use_no_forbidden_services = function()
	local forbidden = {
		"DataStoreService", "MarketplaceService", "TeleportService", "MessagingService",
		"loadstring", "RequestAsync", "GetAsync", "PostAsync", "SoundService", "\"Sound\"",
		"RemoteEvent", "RemoteFunction", "PublishAsync",
	}
	for _, f in { "kit/RunnerCore.luau", "kit/Runner.client.luau", "src/Motion.luau", "kit/MotionTokens.luau" } do
		-- code only: comments may name what the kit does NOT use
		local src = string.gsub(fs.readFile(f), "%-%-%[%[.-%]%]", "")
		src = string.gsub(src, "%-%-[^\n]*", "")
		for _, word in forbidden do
			A.truthy(string.find(src, word, 1, true) == nil, f .. " mentions " .. word)
		end
	end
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
		"out\\..\\kit.rbxl",
	}
	for _, p in bad do
		local r = build({ p })
		A.eq(r.ok, false, "refused: " .. p)
		A.eq(r.code, 2, "exit 2 for " .. p)
	end
	A.eq(build({}).code, 2, "missing argument")
	A.eq(build({ OUT, "extra" }).code, 2, "extra argument")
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

T.refuses_stale_tokens = function()
	local pkg = GEN .. "/pkg_stale"
	copyPackage(pkg)
	fs.writeFile(pkg .. "/kit/kit.motion.json", fs.readFile("kit/kit.motion.json") .. "\n")
	local r = build({ "out/stale.rbxl" }, pkg)
	A.eq(r.code, 2, "stale tokens refused")
	A.truthy(string.find(r.stderr, "stale", 1, true), "message says stale: " .. r.stderr)
	A.truthy(not fs.isFile(pkg .. "/out/stale.rbxl"), "nothing written")
	fs.writeFile(pkg .. "/kit/MotionTokens.luau", (string.gsub(fs.readFile("kit/MotionTokens.luau"), "%-%- source sha256: %x+\n", "")))
	local r2 = build({ "out/stale.rbxl" }, pkg)
	A.eq(r2.code, 2, "missing header refused")
end

-- out/ as a junction (Windows) or symlink (elsewhere) is refused, and nothing
-- is written at the link target.
T.refuses_out_link = function()
	local pkg = GEN .. "/pkg_link"
	local target = GEN .. "/link_target"
	copyPackage(pkg)
	ensureDir(target)
	if fs.metadata(pkg .. "/out").exists then
		removeLink(pkg .. "/out")
	end
	if fs.isFile(target .. "/linked.rbxl") then
		fs.removeFile(target .. "/linked.rbxl")
	end
	local made = makeDirLink(pkg .. "/out", target, "../link_target")
	A.truthy(made.ok, "link made: " .. tostring(made.stderr))
	local r = build({ "out/linked.rbxl" }, pkg)
	removeLink(pkg .. "/out")
	A.eq(r.code, 2, "out link refused: " .. tostring(r.stderr))
	A.truthy(string.find(r.stderr, "symlink or junction", 1, true), "message: " .. r.stderr)
	A.truthy(not fs.isFile(target .. "/linked.rbxl"), "nothing written through the link")
end

-- The target itself as a link (a file symlink on Unix; a junction named like
-- the target on Windows, where file symlinks need extra rights) is refused.
T.refuses_target_link = function()
	local pkg = GEN .. "/pkg_target"
	local elsewhere = GEN .. "/elsewhere"
	copyPackage(pkg)
	ensureDir(pkg .. "/out")
	ensureDir(elsewhere)
	local link = pkg .. "/out/t.rbxl"
	if fs.metadata(link).exists then
		removeLink(link)
	end
	local made
	if process.os == "windows" then
		made = makeDirLink(link, elsewhere, "")
	else
		fs.writeFile(elsewhere .. "/victim.rbxl", "keep")
		made = process.exec("ln", { "-s", "../../elsewhere/victim.rbxl", link })
	end
	A.truthy(made.ok, "link made: " .. tostring(made.stderr))
	local r = build({ "out/t.rbxl", "--overwrite" }, pkg)
	removeLink(link)
	A.eq(r.code, 2, "target link refused: " .. tostring(r.stderr))
	A.truthy(string.find(r.stderr, "symlink or junction", 1, true), "message: " .. r.stderr)
	if process.os ~= "windows" then
		A.eq(fs.readFile(elsewhere .. "/victim.rbxl"), "keep", "link target untouched")
	end
end

return T
