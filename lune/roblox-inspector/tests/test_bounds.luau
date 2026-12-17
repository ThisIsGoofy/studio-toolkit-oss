--!strict
local roblox = require("@lune/roblox")
local lib = require("./lib")

local R = "tig.inspect-result/v0"
local E = "tig.error/v0"
local TOL = 1e-3

-- The fixture definition is the ground truth: angles in degrees, sizes, positions.
local PARTS = {
	{ name = "Yaw30", pos = { 10, 2, -4 }, size = { 4, 1, 2 }, ang = { 0, 30, 0 }, model = false },
	{ name = "Tilted", pos = { -3, 7.5, 1 }, size = { 3, 5, 7 }, ang = { 45, 20, 70 }, model = true },
	{ name = "Roll60", pos = { 0.25, -2, 6 }, size = { 2, 8, 1 }, ang = { 0, 0, 60 }, model = true },
	{ name = "Plain", pos = { 5, 0, 0 }, size = { 1, 1, 1 }, ang = { 0, 0, 0 }, model = false },
}

local function build(path: string)
	local dm, ws = lib.newPlace()
	local model = lib.new("Model", ws, { Name = "Pair" })
	for _, p in PARTS do
		local r = { math.rad(p.ang[1]), math.rad(p.ang[2]), math.rad(p.ang[3]) }
		lib.new("Part", if p.model then model else ws, {
			Name = p.name,
			Anchored = true,
			Size = roblox.Vector3.new(p.size[1], p.size[2], p.size[3]),
			CFrame = roblox.CFrame.new(p.pos[1], p.pos[2], p.pos[3]) * roblox.CFrame.Angles(r[1], r[2], r[3]),
		})
	end
	lib.writePlace(path, dm)
end

local function expected(p: any)
	local r = { math.rad(p.ang[1]), math.rad(p.ang[2]), math.rad(p.ang[3]) }
	-- CFrame.Angles applies Z, then Y, then X: R = Rx * Ry * Rz.
	local M = lib.matmul(lib.matmul(lib.rx(r[1]), lib.ry(r[2])), lib.rz(r[3]))
	return lib.expectedBox(p.pos, p.size, M)
end

local tests = {}

tests.bounds_rotated = function()
	for _, ext in { "rbxl", "rbxlx" } do
		local path = lib.gen("bounds_rotated." .. ext)
		build(path)
		local r = lib.run({ "bounds", path, "--json" })
		lib.eq(r.code, 0, "exit code " .. ext)
		lib.oneObject(r, R, "bounds json " .. ext)
		local res = r.json.result
		lib.eq(res.parts, 4, "part count")
		local exp = {}
		for _, p in PARTS do
			local e = expected(p)
			exp[p.name] = e
			local path2 = if p.model then "Workspace.Pair." .. p.name else "Workspace." .. p.name
			local got = lib.findBy(res.part_boxes, "path", path2)
			lib.boxNear(got, e, TOL, "part " .. p.name .. " " .. ext)
		end
		local pair = lib.findBy(res.containers, "path", "Workspace.Pair")
		lib.boxNear(pair, lib.union({ exp.Tilted, exp.Roll60 }), TOL, "model union " .. ext)
		lib.eq(pair.parts, 2, "model part count")
		local ws = lib.findBy(res.containers, "path", "Workspace")
		lib.boxNear(ws, lib.union({ exp.Yaw30, exp.Tilted, exp.Roll60, exp.Plain }), TOL, "workspace union " .. ext)
		lib.boxNear(res.bounds, lib.union({ exp.Yaw30, exp.Tilted, exp.Roll60, exp.Plain }), TOL, "overall " .. ext)
		-- --path to the model gives the model union.
		local r2 = lib.run({ "bounds", path, "--path", "Workspace.Pair", "--json" })
		lib.eq(r2.code, 0, "exit with --path")
		lib.boxNear(r2.json.result.bounds, lib.union({ exp.Tilted, exp.Roll60 }), TOL, "--path model box")
	end
end

tests.bounds_bad_inputs = function()
	local path = lib.gen("bounds_bad.rbxl")
	build(path)
	local missing = lib.gen("does_not_exist.rbxl")
	local r = lib.run({ "bounds", missing, "--json" })
	lib.eq(r.code, 2, "missing file exit")
	lib.oneObject(r, E, "missing file error object")
	lib.eq(r.json.code, "INPUT_NOT_FOUND", "missing file code")
	lib.contains(r.json.message, "cannot read", "missing file message")
	lib.contains(r.stderr, "cannot read", "missing file stderr")

	local r2 = lib.run({ "bounds", path, "--path", "Workspace.Pair.Nope", "--json" })
	lib.eq(r2.code, 2, "missing --path exit")
	lib.oneObject(r2, E, "missing --path error object")
	lib.eq(r2.json.code, "ARGUMENT_INVALID", "missing --path code")
	lib.contains(r2.json.message, "no child", "missing --path message")
	lib.contains(r2.json.message, "Nope", "names the missing segment")
	lib.eq(r2.json.details.missing_segment, "Nope", "details.missing_segment")

	local r3 = lib.run({ "bounds", path, "--path", "Nope.Pair", "--json" })
	lib.eq(r3.json.details.missing_segment, "Nope", "first missing segment is named")

	local r4 = lib.run({ "bounds", path, "--path", "Workspace.Yaw30", "--json" })
	lib.eq(r4.code, 0, "valid path exit")
	lib.boxNear(r4.json.result.bounds, expected(PARTS[1]), TOL, "valid path box")

	-- Text mode error goes to stderr, nothing JSON on stdout.
	local r5 = lib.run({ "bounds", missing })
	lib.eq(r5.code, 2, "text mode exit")
	lib.contains(r5.stderr, "cannot read", "text mode stderr")
end

tests.bounds_empty_status = function()
	local dm, ws = lib.newPlace()
	lib.new("Folder", ws, { Name = "Nothing" })
	local path = lib.gen("bounds_empty.rbxl")
	lib.writePlace(path, dm)
	local r = lib.run({ "bounds", path, "--json" })
	lib.eq(r.code, 0, "empty exit 0")
	lib.oneObject(r, R, "empty json")
	lib.eq(r.json.status, "empty", "status empty")
	lib.eq(r.json.result.parts, 0, "zero parts")
	local r2 = lib.run({ "bounds", path, "--json", "--fail-empty" })
	lib.eq(r2.code, 5, "--fail-empty exit 5")
	lib.eq(r2.json.status, "empty", "--fail-empty still prints result")
end

tests.adversarial_bounds_zero_size_and_nan = function()
	local dm, ws = lib.newPlace()
	lib.new("Part", ws, { Name = "Zero", Size = roblox.Vector3.new(0, 0, 0), CFrame = roblox.CFrame.new(1, 2, 3) })
	local nanOk = pcall(function()
		lib.new("Part", ws, { Name = "NaN", Size = roblox.Vector3.new(1, 1, 1), CFrame = roblox.CFrame.new(0 / 0, 0, 0) })
	end)
	local infOk = pcall(function()
		lib.new("Part", ws, { Name = "Inf", Size = roblox.Vector3.new(math.huge, 1, 1), CFrame = roblox.CFrame.new(0, 0, 0) })
	end)
	local path = lib.gen("bounds_nan.rbxl")
	lib.writePlace(path, dm)
	local r = lib.run({ "bounds", path, "--json" })
	-- Lead decision 2026-12-16: skipped non-finite parts make the run partial (exit 3).
	if nanOk or infOk then
		lib.eq(r.code, 3, "exit 3 (partial) when parts were skipped")
		lib.eq(r.json.status, "partial", "status partial")
	else
		lib.eq(r.code, 0, "exit 0")
	end
	lib.oneObject(r, R, "json")
	local res = r.json.result
	lib.eq(res.parts, 1, "only the zero-size part is measured")
	local z = lib.findBy(res.part_boxes, "path", "Workspace.Zero")
	lib.boxNear(z, { min = { 1, 2, 3 }, max = { 1, 2, 3 } }, TOL, "zero-size box is a point")
	if nanOk or infOk then
		lib.eq(res.parts_skipped, (if nanOk then 1 else 0) + (if infOk then 1 else 0), "non-finite parts skipped")
		local w = lib.findBy(r.json.warnings, "code", "NON_FINITE_GEOMETRY")
		lib.check(w ~= nil, "NON_FINITE_GEOMETRY warning")
	end
	-- Bare (unquoted) NaN / inf tokens would make the JSON invalid.
	lib.check(not string.find(r.stdout, "[:%[,]%-?[Nn][Aa][Nn]") and not string.find(r.stdout, "[:%[,]%-?[Ii][Nn][Ff]"), "no bare NaN/inf tokens in JSON")
end

tests.adversarial_rotated_part_with_child_part = function()
	-- A part parented under a part: the parent's own box stays its own.
	local dm, ws = lib.newPlace()
	local a = lib.new("Part", ws, { Name = "A", Size = roblox.Vector3.new(2, 2, 2), CFrame = roblox.CFrame.new(0, 0, 0) })
	lib.new("Part", a, { Name = "B", Size = roblox.Vector3.new(2, 2, 2), CFrame = roblox.CFrame.new(10, 0, 0) })
	local path = lib.gen("bounds_nested_parts.rbxm")
	lib.writeModel(path, { a })
	local r = lib.run({ "bounds", path, "--json" })
	lib.eq(r.code, 0, "exit")
	local own = lib.findBy(r.json.result.part_boxes, "path", "A")
	lib.boxNear(own, { min = { -1, -1, -1 }, max = { 1, 1, 1 } }, TOL, "parent part own box")
	lib.boxNear(r.json.result.bounds, { min = { -1, -1, -1 }, max = { 11, 1, 1 } }, TOL, "union with child part")
	lib.eq(r.json.result.parts, 2, "two parts")
end

return tests
