--!strict
local fs = require("@lune/fs")
local roblox = require("@lune/roblox")
local lib = require("./lib")

local R = "tig.inspect-result/v0"
local E = "tig.error/v0"
local COMMANDS = { "tree", "assets", "bounds", "gui", "stats", "scripts" }

local function smallPlace(path: string)
	local dm, ws = lib.newPlace()
	local m = lib.new("Model", ws, { Name = "M" })
	lib.new("Part", m, { Name = "P", Anchored = true })
	lib.new("Script", ws, { Name = "S", Source = "return 1" })
	lib.writePlace(path, dm)
end

local function expectInputError(path: string, code: string?, label: string)
	for _, cmd in COMMANDS do
		local r = lib.run({ cmd, path, "--json" })
		lib.eq(r.code, 2, label .. " " .. cmd .. " exit")
		lib.oneObject(r, E, label .. " " .. cmd .. " error object")
		lib.eq(r.json.exit_code, 2, label .. " exit_code field")
		if code then
			lib.eq(r.json.code, code, label .. " " .. cmd .. " code")
		else
			lib.check(r.json.code == "INPUT_UNSUPPORTED" or r.json.code == "INPUT_UNREADABLE", label .. " code " .. tostring(r.json.code))
		end
		lib.check(type(r.json.message) == "string" and #r.json.message > 0, label .. " message")
		lib.eq(r.json.tool, "roblox-inspector", "tool name")
		lib.eq(r.json.command, cmd, "command echoed")
	end
end

local tests = {}

tests.corrupt_and_wrong_type = function()
	-- Random bytes (deterministic generator) with a place extension.
	local state = 1234
	local bytes = table.create(4096)
	for i = 1, 4096 do
		state = (state * 1103515245 + 12345) % 2147483648
		bytes[i] = string.char(state // 65536 % 256)
	end
	local random = lib.gen("random_bytes.rbxl")
	fs.writeFile(random, table.concat(bytes))
	expectInputError(random, "INPUT_UNSUPPORTED", "random bytes")

	-- Random bytes behind a valid binary header.
	local hdr = lib.gen("header_then_garbage.rbxm")
	fs.writeFile(hdr, "<roblox!\137\255\r\n\26\n" .. table.concat(bytes))
	expectInputError(hdr, "INPUT_UNSUPPORTED", "binary header + garbage")

	-- Truncated binary and XML places (half of a valid file).
	local good = lib.gen("good_for_truncation.rbxl")
	smallPlace(good)
	local data = fs.readFile(good)
	local trunc = lib.gen("truncated.rbxl")
	fs.writeFile(trunc, string.sub(data, 1, math.floor(#data / 2)))
	expectInputError(trunc, "INPUT_UNSUPPORTED", "truncated rbxl")
	local goodX = lib.gen("good_for_truncation.rbxlx")
	smallPlace(goodX)
	local dataX = fs.readFile(goodX)
	local truncX = lib.gen("truncated.rbxlx")
	fs.writeFile(truncX, string.sub(dataX, 1, math.floor(#dataX / 2)))
	expectInputError(truncX, "INPUT_UNSUPPORTED", "truncated rbxlx")

	-- Empty file.
	local empty = lib.gen("empty.rbxl")
	fs.writeFile(empty, "")
	expectInputError(empty, "INPUT_UNSUPPORTED", "empty file")

	-- A text file.
	local txt = lib.gen("notes.txt")
	fs.writeFile(txt, "this is not a place\n")
	expectInputError(txt, "INPUT_UNSUPPORTED", ".txt file")

	-- A valid place renamed to .txt is still refused (type comes from the extension).
	local renamed = lib.gen("place_renamed.txt")
	fs.writeFile(renamed, data)
	expectInputError(renamed, "INPUT_UNSUPPORTED", "place renamed .txt")

	-- A directory with a place extension.
	local dir = lib.gen("a_directory.rbxl")
	if not fs.isDir(dir) then
		fs.writeDir(dir)
	end
	expectInputError(dir, "INPUT_NOT_A_FILE", "directory")
end

tests.json_single_object = function()
	local path = lib.gen("json_single.rbxl")
	smallPlace(path)
	local cases = {}
	for _, cmd in COMMANDS do
		table.insert(cases, { args = { cmd, path, "--json" }, schema = R, code = 0 })
	end
	table.insert(cases, { args = { "tree", path, "--json", "--path", "Workspace.M" }, schema = R, code = 0 })
	table.insert(cases, { args = { "tree", lib.gen("nope.rbxl"), "--json" }, schema = E, code = 2 })
	table.insert(cases, { args = { "frobnicate", path, "--json" }, schema = E, code = 2 })
	table.insert(cases, { args = { "tree", path, "--json", "--bogus" }, schema = E, code = 2 })
	table.insert(cases, { args = { "tree", path, "--json", "--max-depth", "-1" }, schema = E, code = 2 })
	table.insert(cases, { args = { "tree", path, "--json", "--limit", "0" }, schema = E, code = 2 })
	table.insert(cases, { args = { "tree", "--json" }, schema = E, code = 2 })
	table.insert(cases, { args = { "--json" }, schema = E, code = 2 })
	table.insert(cases, { args = { "tree", path, "--json", "--path", "Bad\\" }, schema = E, code = 2 })
	table.insert(cases, { args = { "tree", path, "--json", "--path", "A..B" }, schema = E, code = 2 })
	for _, c in cases do
		local r = lib.run(c.args)
		local label = table.concat(c.args, " ")
		lib.eq(r.code, c.code, "exit for " .. label)
		lib.oneObject(r, c.schema, label)
		-- Exactly one line of JSON: one object, nothing before or after.
		local _, newlines = string.gsub(r.stdout, "\n", "")
		lib.eq(newlines, 1, "single line for " .. label)
		if c.schema == R then
			for _, k in { "schema", "tool", "tool_version", "command", "status", "input", "params", "warnings", "result" } do
				lib.check(r.json[k] ~= nil, "envelope field " .. k .. " in " .. label)
			end
			lib.check(type(r.json.input.sha256) == "string" and #r.json.input.sha256 == 64, "sha256 present")
			lib.eq(r.json.input.size, #fs.readFile(path), "input size")
		end
	end
	-- --no-hash gives a null sha256.
	local r = lib.run({ "tree", path, "--json", "--no-hash" })
	lib.eq(r.json.input.sha256, nil, "--no-hash")
	-- --help works and exits 0.
	local h = lib.run({ "--help" })
	lib.eq(h.code, 0, "--help exit")
	lib.contains(h.stdout, "usage:", "--help text")
	-- The input file is never modified.
	local before = fs.readFile(path)
	for _, cmd in COMMANDS do
		lib.run({ cmd, path, "--json" })
	end
	lib.check(fs.readFile(path) == before, "input file unchanged")
end

tests.non_ascii_paths_and_names = function()
	local dir = lib.gen("مجلد عربي")
	if not fs.isDir(dir) then
		fs.writeDir(dir)
	end
	local path = dir .. "/مكان_تجربة.rbxl"
	local dm, ws = lib.newPlace()
	local castle = lib.new("Model", ws, { Name = "قلعة" })
	lib.new("Part", castle, { Name = "حجر", Anchored = true, Size = roblox.Vector3.new(2, 4, 6), CFrame = roblox.CFrame.new(1, 2, 3) })
	lib.new("Script", castle, { Name = "سكربت ✓ 🚀", Source = "return 1" })
	lib.writePlace(path, dm)
	local r = lib.run({ "tree", path, "--json" })
	lib.eq(r.code, 0, "tree on Arabic path (stderr: " .. r.stderr .. ")")
	lib.oneObject(r, R, "tree json")
	lib.eq(r.json.input.path, path, "input path echoed exactly")
	lib.check(lib.findBy(r.json.result.nodes, "path", "Workspace.قلعة.حجر") ~= nil, "Arabic instance path")
	lib.check(lib.findBy(r.json.result.nodes, "name", "سكربت ✓ 🚀") ~= nil, "emoji name")
	local r2 = lib.run({ "bounds", path, "--path", "Workspace.قلعة", "--json" })
	lib.eq(r2.code, 0, "bounds with Arabic --path")
	lib.boxNear(r2.json.result.bounds, { min = { 0, 0, 0 }, max = { 2, 4, 6 } }, 1e-3, "box under Arabic path")
	local r3 = lib.run({ "tree", path })
	lib.eq(r3.code, 0, "text mode")
	lib.contains(r3.stdout, "قلعة", "Arabic in text output")
	local r4 = lib.run({ "tree", path, "--path", "Workspace.قصر", "--json" })
	lib.eq(r4.code, 2, "missing Arabic segment")
	lib.eq(r4.json.details.missing_segment, "قصر", "missing Arabic segment named")
	-- Missing Arabic file path.
	local r5 = lib.run({ "tree", dir .. "/غير_موجود.rbxl", "--json" })
	lib.eq(r5.code, 2, "missing Arabic file")
	lib.contains(r5.json.message, "غير_موجود", "Arabic path in message")
end

return tests
