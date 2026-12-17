--!strict
-- Shared helpers for the inspector tests: locating the package, running the
-- CLI as a subprocess, decoding its JSON, and small assertions.

local fs = require("@lune/fs")
local process = require("@lune/process")
local roblox = require("@lune/roblox")
local serde = require("@lune/serde")
local jsonstrict = require("./jsonstrict")

local lib = {}

-- Package root, relative to the current directory (repo root or package).
local function findRoot(): string
	for _, c in { "lune/roblox-inspector", ".", ".." } do
		if fs.isFile(c .. "/inspect.luau") and fs.isDir(c .. "/tests") then
			return c
		end
	end
	error("run the tests from the repository root or from lune/roblox-inspector")
end

lib.ROOT = findRoot()
lib.INSPECT = lib.ROOT .. "/inspect.luau"
lib.GEN = lib.ROOT .. "/tests/_generated"
lib.LUNE = process.env.TIG_LUNE or "lune"

function lib.ensureGen()
	if not fs.isDir(lib.GEN) then
		fs.writeDir(lib.GEN)
	end
end

function lib.gen(name: string): string
	lib.ensureGen()
	return lib.GEN .. "/" .. name
end

export type RunResult = { code: number, stdout: string, stderr: string, json: any?, json_error: string?, strict: any?, strict_error: string? }

lib.NULL = jsonstrict.NULL

-- Runs the inspector with the given arguments.
function lib.run(args: { string }): RunResult
	local full = { "run", lib.INSPECT }
	for _, a in args do
		table.insert(full, a)
	end
	local r = process.exec(lib.LUNE, full)
	local out: RunResult = { code = r.code, stdout = r.stdout, stderr = r.stderr, json = nil, json_error = nil }
	local ok, decoded = pcall(serde.decode, "json", r.stdout)
	if ok then
		out.json = decoded
	else
		out.json_error = tostring(decoded)
	end
	-- Strict decode keeps nulls, so key presence can be checked.
	local ok2, strict = pcall(jsonstrict.decode, r.stdout)
	if ok2 then
		out.strict = strict
	else
		out.strict_error = tostring(strict)
	end
	return out
end

-- Runs a timed subprocess (used by the measurement script).
function lib.exec(cmd: string, args: { string })
	return process.exec(cmd, args)
end

function lib.writePlace(path: string, dm: any)
	local xml = string.match(path, "%.rbxlx$") ~= nil
	fs.writeFile(path, roblox.serializePlace(dm, xml))
end

function lib.writeModel(path: string, instances: { any })
	local xml = string.match(path, "%.rbxmx$") ~= nil
	fs.writeFile(path, roblox.serializeModel(instances, xml))
end

function lib.newPlace(): (any, any)
	local dm = roblox.Instance.new("DataModel")
	return dm, dm:GetService("Workspace")
end

function lib.new(class: string, parent: any?, props: { [string]: any }?): any
	local inst = roblox.Instance.new(class)
	if props then
		for k, v in props do
			inst[k] = v
		end
	end
	if parent then
		inst.Parent = parent
	end
	return inst
end

-- Assertions: each failure raises with a message; the runner records it.
function lib.check(cond: any, msg: string)
	if not cond then
		error("check failed: " .. msg, 2)
	end
end

function lib.eq(a: any, b: any, msg: string)
	if a ~= b then
		error(string.format("check failed: %s (got %s, expected %s)", msg, tostring(a), tostring(b)), 2)
	end
end

function lib.near(a: number, b: number, tol: number, msg: string)
	if type(a) ~= "number" or type(b) ~= "number" or math.abs(a - b) > tol or a ~= a then
		error(string.format("check failed: %s (got %s, expected %s, tol %g)", msg, tostring(a), tostring(b), tol), 2)
	end
end

function lib.contains(hay: string, needle: string, msg: string)
	if not string.find(hay, needle, 1, true) then
		error(string.format("check failed: %s (%q not found in %q)", msg, needle, string.sub(hay, 1, 400)), 2)
	end
end

-- Exactly one JSON object on stdout with the expected schema.
function lib.oneObject(r: RunResult, schema: string, msg: string)
	if r.json == nil then
		error(string.format("check failed: %s: stdout is not one JSON value (%s); stdout=%q stderr=%q", msg, tostring(r.json_error), string.sub(r.stdout, 1, 300), string.sub(r.stderr, 1, 300)), 2)
	end
	local trimmed = string.gsub(r.stdout, "^%s+", "")
	trimmed = string.gsub(trimmed, "%s+$", "")
	if string.sub(trimmed, 1, 1) ~= "{" or string.sub(trimmed, -1) ~= "}" then
		error("check failed: " .. msg .. ": stdout is not a JSON object", 2)
	end
	if r.json.schema ~= schema then
		error(string.format("check failed: %s: schema %s, expected %s (stderr=%q)", msg, tostring(r.json.schema), schema, string.sub(r.stderr, 1, 400)), 2)
	end
end

-- Checks that every key is present (null allowed) in a strictly decoded
-- object; `nullKeys` must be present and null.
function lib.keys(obj: any, keys: { string }, msg: string, nullKeys: { string }?)
	if type(obj) ~= "table" then
		error("check failed: " .. msg .. ": not an object (" .. tostring(obj) .. ")", 2)
	end
	for _, k in keys do
		if obj[k] == nil then
			error("check failed: " .. msg .. ": key '" .. k .. "' missing", 2)
		end
	end
	for _, k in nullKeys or {} do
		if obj[k] ~= jsonstrict.NULL then
			error("check failed: " .. msg .. ": key '" .. k .. "' should be null, got " .. tostring(obj[k]), 2)
		end
	end
end

function lib.findBy(list: { any }, key: string, value: any): any?
	for _, x in list do
		if x[key] == value then
			return x
		end
	end
	return nil
end

-- Independent rotation matrices built from angles (radians). Row-major 3x3.
function lib.rx(a: number): { { number } }
	local c, s = math.cos(a), math.sin(a)
	return { { 1, 0, 0 }, { 0, c, -s }, { 0, s, c } }
end
function lib.ry(a: number): { { number } }
	local c, s = math.cos(a), math.sin(a)
	return { { c, 0, s }, { 0, 1, 0 }, { -s, 0, c } }
end
function lib.rz(a: number): { { number } }
	local c, s = math.cos(a), math.sin(a)
	return { { c, -s, 0 }, { s, c, 0 }, { 0, 0, 1 } }
end
function lib.matmul(a: { { number } }, b: { { number } }): { { number } }
	local m = {}
	for i = 1, 3 do
		m[i] = {}
		for j = 1, 3 do
			local s = 0
			for k = 1, 3 do
				s += a[i][k] * b[k][j]
			end
			m[i][j] = s
		end
	end
	return m
end

-- Expected AABB of a box of size (sx,sy,sz) at pos with rotation R, using
-- the half-extent formula e_i = sum_j |R_ij| * h_j (not the corner loop).
function lib.expectedBox(pos: { number }, size: { number }, R: { { number } }): { min: { number }, max: { number } }
	local h = { size[1] / 2, size[2] / 2, size[3] / 2 }
	local mn, mx = {}, {}
	for i = 1, 3 do
		local e = math.abs(R[i][1]) * h[1] + math.abs(R[i][2]) * h[2] + math.abs(R[i][3]) * h[3]
		mn[i] = pos[i] - e
		mx[i] = pos[i] + e
	end
	return { min = mn, max = mx }
end

function lib.union(boxes: { { min: { number }, max: { number } } }): { min: { number }, max: { number } }
	local mn = { math.huge, math.huge, math.huge }
	local mx = { -math.huge, -math.huge, -math.huge }
	for _, b in boxes do
		for i = 1, 3 do
			mn[i] = math.min(mn[i], b.min[i])
			mx[i] = math.max(mx[i], b.max[i])
		end
	end
	return { min = mn, max = mx }
end

function lib.boxNear(got: any, exp: { min: { number }, max: { number } }, tol: number, msg: string)
	if got == nil or got.min == nil or got.max == nil then
		error("check failed: " .. msg .. ": no box", 2)
	end
	for i = 1, 3 do
		if math.abs(got.min[i] - exp.min[i]) > tol or math.abs(got.max[i] - exp.max[i]) > tol then
			error(
				string.format(
					"check failed: %s axis %d: got [%g, %g], expected [%g, %g]",
					msg, i, got.min[i], got.max[i], exp.min[i], exp.max[i]
				),
				2
			)
		end
		if math.abs(got.size[i] - (exp.max[i] - exp.min[i])) > tol then
			error(string.format("check failed: %s size axis %d", msg, i), 2)
		end
	end
end

return lib
