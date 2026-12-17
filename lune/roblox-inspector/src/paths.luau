--!strict
-- Dot-separated instance paths.
--   '.' inside a name   -> '\.'
--   '\' inside a name   -> '\\'
--   an empty name       -> the whole segment '\e'
--   elided segments     -> the whole segment '\~N' (N segments omitted; only
--                          in output, see walk.luau; never accepted by --path)
-- So every printed, non-elided path resolves back with --path.

local paths = {}

function paths.escape(name: string): string
	if name == "" then
		return "\\e"
	end
	return (string.gsub(name, "[%.\\]", function(c: string): string
		return "\\" .. c
	end))
end

function paths.join(parent: string?, name: string): string
	local e = paths.escape(name)
	if parent == nil or parent == "" then
		return e
	end
	return parent .. "." .. e
end

function paths.elision(omitted: number): string
	return "\\~" .. tostring(omitted)
end

-- Returns the list of segments (unescaped names), or nil and a reason.
function paths.split(path: string): ({ string }?, string?)
	if path == "" then
		return nil, "path is empty"
	end
	local segs: { string } = {}
	local cur: { string } = {}
	local segStart = true
	local emptyToken = false
	local i = 1
	local n = #path
	local function finish(): string?
		if emptyToken then
			table.insert(segs, "")
		elseif #cur == 0 then
			return "path has an empty segment (write an empty name as '\\e')"
		else
			table.insert(segs, table.concat(cur))
		end
		cur = {}
		segStart = true
		emptyToken = false
		return nil
	end
	while i <= n do
		local c = string.sub(path, i, i)
		if c == "\\" then
			if i == n then
				return nil, "path ends with an unpaired '\\'"
			end
			local nx = string.sub(path, i + 1, i + 1)
			local after = string.sub(path, i + 2, i + 2)
			if nx == "e" and segStart and (after == "" or after == ".") then
				emptyToken = true
				segStart = false
				i += 2
			elseif nx == "~" and segStart then
				return nil, "path contains an elision marker '\\~'; it was shortened for output (use --max-path-length 0 for full paths)"
			elseif nx == "." or nx == "\\" then
				if emptyToken then
					return nil, "'\\e' must be a whole segment"
				end
				table.insert(cur, nx)
				segStart = false
				i += 2
			else
				return nil, "invalid escape '\\" .. nx .. "' (allowed: '\\.', '\\\\', and '\\e' as a whole segment)"
			end
		elseif c == "." then
			local err = finish()
			if err then
				return nil, err
			end
			i += 1
		else
			if emptyToken then
				return nil, "'\\e' must be a whole segment"
			end
			table.insert(cur, c)
			segStart = false
			i += 1
		end
	end
	local err = finish()
	if err then
		return nil, err
	end
	return segs, nil
end

return paths
