--!strict
-- Roblox Inspector (Stream F): inspect .rbxl/.rbxlx/.rbxm/.rbxmx files
-- without Studio. See README.md and specs/roblox-inspector.md.
--
-- lune run lune/roblox-inspector/inspect.luau <command> <file> [options]

local process = require("@lune/process")
local stdio = require("@lune/stdio")

local config = require("./src/config")
local errors = require("./src/errors")
local json = require("./src/json")
local load = require("./src/load")
local text = require("./src/text")
local walk = require("./src/walk")
local warnings = require("./src/warnings")

local TOOL = "roblox-inspector"
local TOOL_VERSION = "0.0.0"
local RESULT_SCHEMA = "tig.inspect-result/v0"
local ERROR_SCHEMA = "tig.error/v0"

local COMMANDS: { [string]: any } = {
	tree = require("./src/commands/tree"),
	assets = require("./src/commands/assets"),
	bounds = require("./src/commands/bounds"),
	gui = require("./src/commands/gui"),
	stats = require("./src/commands/stats"),
	scripts = require("./src/commands/scripts"),
}

local USAGE = [[
usage: lune run lune/roblox-inspector/inspect.luau <command> <file> [options]

Inspect a Roblox place or model file (.rbxl, .rbxlx, .rbxm, .rbxmx) without
Studio. Scripts are never executed; source text is printed only with
--show-source.

commands:
  tree      hierarchy (name, class, path, children_count), depth-limited
  assets    asset references (mesh, texture, image, sound, animation, font, other)
  bounds    rotation-aware axis-aligned bounds of parts, models and folders
  gui       ScreenGui / SurfaceGui / BillboardGui trees and layout properties
  stats     counts by class family, heuristic flags, triangle hint
  scripts   scripts: class, path, Enabled/Disabled, source length

options:
  --path P            start at this instance (dot-separated; '\.' is a dot
                      inside a name, '\\' a backslash, a whole segment '\e'
                      an empty name)
  --json              print exactly one JSON object to stdout
  --max-depth N       tree depth (default 6)
  --limit N           list at most N items in the main list of the command
  --show-source       scripts: include source text
  --threshold K=V     stats: override a flag threshold (repeatable)
  --no-hash           do not compute the input's sha256
  --fail-empty        exit 5 when nothing was found
  --max-path-length N printed paths longer than N bytes are shortened with
                      a '\~K' segment (K segments omitted); default 1024,
                      0 = never shorten
  --                  end of options (a file name may then start with '-')
  -h, --help          show this help (with --json: a tig.help/v0 object)

exit codes: 0 ok/empty, 1 internal, 2 input or argument error, 3 partial
(bounds skipped non-finite parts), 5 empty with --fail-empty.
]]

local function writeOut(s: string)
	stdio.write(s)
end

local function writeErr(s: string)
	stdio.ewrite(s)
end

local function argError(msg: string): never
	errors.raise("ARGUMENT_INVALID", 2, msg, {})
end

local function parseInt(name: string, v: string?, min: number): number
	if v == nil then
		argError(name .. " needs a value")
	end
	local n = tonumber(v)
	if n == nil or n ~= math.floor(n) or n < min or n > 2 ^ 31 then
		argError(string.format("%s must be an integer >= %d, got '%s'", name, min, tostring(v)))
	end
	return n :: number
end

type Opts = {
	command: string?,
	file: string?,
	path: string?,
	json: boolean,
	max_depth: number?,
	limit: number?,
	show_source: boolean,
	no_hash: boolean,
	fail_empty: boolean,
	help: boolean,
	max_path_length: number?,
	thresholds: { [string]: number },
}

local BOOLEAN_FLAGS = {
	["--json"] = true,
	["--show-source"] = true,
	["--no-hash"] = true,
	["--fail-empty"] = true,
	["--help"] = true,
	["-h"] = true,
}

local function parseArgs(args: { string }, opts: Opts)
	local positional = {}
	local i = 1
	local endOfOptions = false
	while i <= #args do
		local a = args[i]
		if endOfOptions then
			table.insert(positional, a)
			i += 1
			continue
		end
		if a == "--" then
			endOfOptions = true
			i += 1
			continue
		end
		local key, inline = string.match(a, "^(%-%-[%w%-]+)=(.*)$")
		if not key then
			key = a
		elseif BOOLEAN_FLAGS[key] then
			argError(key .. " takes no value, got '" .. a .. "'")
		end
		local function value(): string?
			if inline ~= nil then
				return inline
			end
			i += 1
			return args[i]
		end
		if key == "-h" or key == "--help" then
			opts.help = true
		elseif key == "--json" then
			opts.json = true
		elseif key == "--show-source" then
			opts.show_source = true
		elseif key == "--no-hash" then
			opts.no_hash = true
		elseif key == "--fail-empty" then
			opts.fail_empty = true
		elseif key == "--path" then
			local v = value()
			if v == nil then
				argError("--path needs a value")
			end
			opts.path = v
		elseif key == "--max-depth" then
			opts.max_depth = parseInt("--max-depth", value(), 0)
		elseif key == "--limit" then
			opts.limit = parseInt("--limit", value(), 1)
		elseif key == "--max-path-length" then
			opts.max_path_length = parseInt("--max-path-length", value(), 0)
		elseif key == "--threshold" then
			local v = value()
			local k, num = string.match(v or "", "^([%w_]+)=(.+)$")
			local n = tonumber(num)
			if not k or n == nil or n ~= n then
				argError("--threshold must look like name=number, got '" .. tostring(v) .. "'")
			end
			opts.thresholds[k :: string] = n :: number
		elseif string.sub(a, 1, 1) == "-" and #a > 1 then
			argError("unknown option '" .. a .. "'")
		else
			table.insert(positional, a)
		end
		i += 1
	end
	opts.command = positional[1]
	opts.file = positional[2]
	if #positional > 2 then
		argError("unexpected argument '" .. positional[3] .. "'")
	end
end

local function run(opts: Opts): (any, number)
	local args = table.clone(process.args)
	parseArgs(args, opts)
	if opts.help then
		if opts.json then
			local names = {}
			for k in COMMANDS do
				table.insert(names, k)
			end
			table.sort(names)
			writeOut(json.encode({
				schema = "tig.help/v0",
				tool = TOOL,
				tool_version = TOOL_VERSION,
				commands = json.array(names),
				usage = USAGE,
			}) .. "\n")
		else
			writeOut(USAGE)
		end
		return nil, -1
	end
	if opts.command == nil then
		argError("missing <command>")
	end
	local cmd = COMMANDS[opts.command :: string]
	if not cmd then
		argError("unknown command '" .. tostring(opts.command) .. "'; expected tree, assets, bounds, gui, stats or scripts")
	end
	if opts.file == nil then
		argError("missing <file>")
	end
	if opts.show_source and opts.command ~= "scripts" then
		argError("--show-source applies only to the scripts command")
	end
	if next(opts.thresholds) ~= nil and opts.command ~= "stats" then
		argError("--threshold applies only to the stats command")
	end

	local thresholds = table.clone(config.thresholds)
	for k, v in opts.thresholds do
		thresholds[k] = v
	end

	local warn = warnings.new()
	local loaded = load.file(opts.file :: string, opts.no_hash)
	local starts: { any } = loaded.roots
	local label = "<root>"
	if opts.path then
		local r = load.resolve(loaded.roots, opts.path :: string, warn)
		starts = { r :: any }
		label = r.path
	end
	local ctx = {
		opts = opts,
		starts = starts,
		start_label = label,
		has_path = opts.path ~= nil,
		file_kind = loaded.kind,
		warn = warn,
		thresholds = thresholds,
		cap = opts.max_path_length or walk.DEFAULT_CAP,
	}
	local out = cmd(ctx)
	local params: { [string]: any } = {
		path = json.N(opts.path),
		limit = json.N(opts.limit),
		no_hash = opts.no_hash,
		max_path_length = opts.max_path_length or walk.DEFAULT_CAP,
	}
	if opts.command == "tree" then
		params.max_depth = opts.max_depth or 6
	elseif opts.command == "scripts" then
		params.show_source = opts.show_source
	elseif opts.command == "stats" then
		params.thresholds = thresholds
	end
	local envelope = {
		schema = RESULT_SCHEMA,
		tool = TOOL,
		tool_version = TOOL_VERSION,
		command = opts.command,
		status = out.status,
		input = {
			path = opts.file,
			size = loaded.size,
			sha256 = json.N(loaded.sha256),
			kind = loaded.kind,
			encoding = loaded.encoding,
		},
		params = params,
		warnings = warn:list(),
		result = out.result,
	}
	local code = 0
	if out.status == "partial" then
		code = 3
	elseif out.status == "empty" and opts.fail_empty then
		code = 5
	end
	if opts.json then
		writeOut(json.encode(envelope) .. "\n")
	else
		local lines = out.text or {}
		if out.status == "empty" then
			table.insert(lines, "(empty: nothing found)")
		end
		-- Each line is escaped on its own: names cannot inject lines or
		-- terminal control sequences.
		local clean = table.create(#lines)
		for i, l in lines do
			clean[i] = text.clean(l)
		end
		writeOut(table.concat(clean, "\n") .. "\n")
		-- Warnings in full; info-level notices (UNSET_PROPERTY) as one summary
		-- line, since every real place has many. --json lists them all.
		local infoGroups, infoCount = 0, 0
		for _, w in envelope.warnings do
			if w.severity == "info" then
				infoGroups += 1
				infoCount += w.count
			else
				writeErr(string.format("warning: %s: %s (x%d)\n", w.code, text.clean(w.message), w.count))
			end
		end
		if infoGroups > 0 then
			writeErr(string.format("info: %d unset propert%s in %d group(s) (UNSET_PROPERTY); details with --json\n", infoCount, if infoCount == 1 then "y" else "ies", infoGroups))
		end
	end
	return envelope, code
end

local opts: Opts = {
	json = false,
	show_source = false,
	no_hash = false,
	fail_empty = false,
	help = false,
	thresholds = {},
}
-- Detect --json before parsing, so even a parse error is reported as JSON.
for _, a in process.args do
	if a == "--" then
		break
	end
	-- "--json=VALUE" is rejected by the parser, but the rejection is still
	-- reported as a JSON error object.
	if a == "--json" or string.sub(a, 1, 7) == "--json=" then
		opts.json = true
	end
end

local traceback: string? = nil
local ok, res, code = xpcall(run, function(e)
	if not errors.is(e) then
		traceback = debug.traceback(tostring(e), 2)
	end
	return e
end, opts)

if ok then
	process.exit(if code == -1 then 0 else code)
end

local e = res
local errObj
if errors.is(e) then
	errObj = e
	if e.code == "ARGUMENT_INVALID" and e.details.path == nil and e.details.missing_segment == nil then
		writeErr(USAGE)
	end
else
	writeErr("internal error:\n" .. tostring(traceback or e) .. "\n")
	errObj = errors.new("INTERNAL", 1, "internal error: " .. tostring(e), {})
end
writeErr("error: " .. text.clean(errObj.message) .. "\n")
if opts.json then
	writeOut(json.encode({
		schema = ERROR_SCHEMA,
		tool = TOOL,
		command = json.N(opts.command),
		code = errObj.code,
		exit_code = errObj.exit_code,
		message = errObj.message,
		details = errObj.details,
	}) .. "\n")
end
process.exit(errObj.exit_code)
