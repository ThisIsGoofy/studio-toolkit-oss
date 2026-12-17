--!strict
-- Reading and parsing the input file, and resolving --path.

local fs = require("@lune/fs")
local roblox = require("@lune/roblox")
local serde = require("@lune/serde")

local errors = require("./errors")
local json = require("./json")
local paths = require("./paths")
local read = require("./read")
local walk = require("./walk")

local load = {}

local KINDS: { [string]: string } = {
	rbxl = "place",
	rbxlx = "place",
	rbxm = "model",
	rbxmx = "model",
}

export type Root = walk.Node

export type Loaded = {
	kind: string, -- "place" | "model"
	encoding: string, -- "binary" | "xml"
	size: number,
	sha256: string?,
	roots: { Root },
}

function load.file(path: string, noHash: boolean): Loaded
	local okMeta, meta = pcall(fs.metadata, path)
	if not okMeta then
		errors.raise("INPUT_UNREADABLE", 2, "cannot read " .. path .. ": " .. read.reason(meta), { path = path })
	end
	if not meta.exists then
		errors.raise("INPUT_NOT_FOUND", 2, "cannot read " .. path .. ": file not found", { path = path })
	end
	if meta.kind ~= "file" then
		errors.raise(
			"INPUT_NOT_A_FILE",
			2,
			"cannot read " .. path .. ": not a regular file (" .. tostring(meta.kind) .. ")",
			{ path = path }
		)
	end
	local ext = string.lower(string.match(path, "%.([^%./\\]+)$") or "")
	local kind = KINDS[ext]
	if not kind then
		errors.raise(
			"INPUT_UNSUPPORTED",
			2,
			"unsupported file type '." .. ext .. "': expected .rbxl, .rbxlx, .rbxm or .rbxmx",
			{ path = path, extension = ext }
		)
	end
	local okRead, contents = pcall(fs.readFile, path)
	if not okRead then
		errors.raise("INPUT_UNREADABLE", 2, "cannot read " .. path .. ": " .. read.reason(contents), { path = path })
	end
	local size = #contents
	local encoding
	local parseable = contents
	if string.sub(contents, 1, 8) == "<roblox!" then
		encoding = "binary"
	else
		-- XML: Lune only recognises a document that starts with "<roblox".
		-- Strip a UTF-8 BOM, leading whitespace, an XML declaration and
		-- comments, then hand Lune the rest. Hashing uses the original bytes.
		local rest = contents
		if string.sub(rest, 1, 3) == "\239\187\191" then
			rest = string.sub(rest, 4)
		end
		local guard = 0
		while guard < 64 do
			guard += 1
			local before = rest
			rest = string.gsub(rest, "^%s+", "")
			if string.sub(rest, 1, 5) == "<?xml" then
				local close = string.find(rest, "?>", 6, true)
				if close then
					rest = string.sub(rest, close + 2)
				end
			elseif string.sub(rest, 1, 4) == "<!--" then
				local close = string.find(rest, "-->", 5, true)
				if close then
					rest = string.sub(rest, close + 3)
				end
			end
			if rest == before then
				break
			end
		end
		if string.match(rest, "^<roblox[%s>/]") then
			encoding = "xml"
			parseable = rest
		else
			errors.raise(
				"INPUT_UNSUPPORTED",
				2,
				"not a Roblox " .. kind .. " file: the header is neither binary '<roblox!' nor XML '<roblox'",
				{ path = path }
			)
		end
	end
	local sha: string? = nil
	if not noHash then
		sha = serde.hash("sha256", contents)
	end
	local roots: { Root } = {}
	if kind == "place" then
		local ok, res = pcall(roblox.deserializePlace, parseable)
		if not ok then
			errors.raise(
				"INPUT_UNSUPPORTED",
				2,
				"cannot parse place file: " .. read.reason(res),
				{ path = path, encoding = encoding }
			)
		end
		for _, child in res:GetChildren() do
			table.insert(roots, walk.start(child, paths.escape(child.Name), 1))
		end
	else
		local ok, res = pcall(roblox.deserializeModel, parseable)
		if not ok then
			errors.raise(
				"INPUT_UNSUPPORTED",
				2,
				"cannot parse model file: " .. read.reason(res),
				{ path = path, encoding = encoding }
			)
		end
		for _, inst in res do
			table.insert(roots, walk.start(inst, paths.escape(inst.Name), 1))
		end
	end
	return {
		kind = kind :: string,
		encoding = encoding :: string,
		size = size,
		sha256 = sha,
		roots = roots,
	}
end

-- Resolves a --path against the roots. Same-named siblings are all
-- searched, depth-first in file order: the first full match is used. If more
-- than one instance matches the whole path, an AMBIGUOUS_PATH warning gives
-- the count. When nothing matches, ARGUMENT_INVALID names the first segment
-- that no branch could match (at the deepest level any branch reached).
function load.resolve(roots: { Root }, path: string, warn: any): Root
	local segs, why = paths.split(path)
	if not segs then
		errors.raise("ARGUMENT_INVALID", 2, "invalid --path '" .. path .. "': " .. tostring(why), { path = path })
	end
	local list = segs :: { string }
	local n = #list
	local first: any = nil
	local matches = 0
	local deepest = 0 -- number of segments matched by the best branch
	-- Stack entries: {inst, k} = inst matched segment k.
	local stack: { { any } } = {}
	for i = #roots, 1, -1 do
		local inst = roots[i].inst
		if inst.Name == list[1] then
			table.insert(stack, { inst, 1 })
		end
	end
	while #stack > 0 do
		local top = table.remove(stack) :: { any }
		local inst, k = top[1], top[2]
		if k > deepest then
			deepest = k
		end
		if k == n then
			matches += 1
			if not first then
				first = inst
			end
		else
			local kids = inst:GetChildren()
			local want = list[k + 1]
			for j = #kids, 1, -1 do
				if kids[j].Name == want then
					table.insert(stack, { kids[j], k + 1 })
				end
			end
		end
	end
	if not first then
		local seg = list[deepest + 1]
		local parent: string? = nil
		for i = 1, deepest do
			parent = paths.join(parent, list[i])
		end
		local under = if parent then "'" .. parent .. "'" else "the file root"
		errors.raise(
			"ARGUMENT_INVALID",
			2,
			string.format("--path: no child named '%s' under %s", seg, under),
			{ path = path, missing_segment = seg, segment_index = deepest + 1, parent = parent or json.null }
		)
	end
	local full: string? = nil
	for i = 1, n do
		full = paths.join(full, list[i])
	end
	if matches > 1 then
		warn:add(
			"AMBIGUOUS_PATH",
			"several instances match this path; the first in file order was used",
			full,
			{ matches = matches }
		)
	end
	return walk.start(first, full :: string, n)
end

return load
