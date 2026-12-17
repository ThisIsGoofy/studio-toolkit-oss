--!strict
-- `scripts`: name, class, path, Enabled/Disabled and source length.
-- Source text only with --show-source. Scripts are never executed.

local json = require("../json")
local read = require("../read")
local walk = require("../walk")

local N = json.N

return function(ctx: any)
	local warn = ctx.warn
	local limit = ctx.opts.limit
	local show = ctx.opts.show_source == true
	local list = json.array()
	local total = 0
	local byClass: { [string]: number } = {}
	walk.preorder(ctx.starts, nil, function(node)
		local inst = node.inst
		if not inst:IsA("LuaSourceContainer") then
			return
		end
		total += 1
		byClass[inst.ClassName] = (byClass[inst.ClassName] or 0) + 1
		if limit and #list >= limit then
			return
		end
		local p = node.path
		local src, okSrc = read.prop(inst, "Source", warn, p)
		local enabled, disabled = nil, nil
		if inst:IsA("BaseScript") then
			local e, okE = read.prop(inst, "Enabled", warn, p)
			if okE and type(e) == "boolean" then
				enabled = e
				disabled = not e
			else
				local d, okD = read.prop(inst, "Disabled", warn, p)
				if okD and type(d) == "boolean" then
					disabled = d
					enabled = not d
				end
			end
		end
		local entry = {
			name = inst.Name,
			class = inst.ClassName,
			path = p,
			enabled = N(enabled),
			disabled = N(disabled),
			source_length = N(if okSrc and type(src) == "string" then #src else nil),
		}
		if show and okSrc and type(src) == "string" then
			entry.source = src
		end
		table.insert(list, entry)
		return
	end, ctx.cap)
	local truncated = #list < total
	if truncated then
		warn:add("LIMIT_REACHED", string.format("--limit %d reached; %d of %d scripts listed", limit, #list, total))
	end
	local text = {}
	for _, s in list do
		table.insert(
			text,
			string.format(
				"%-14s %-8s %7s bytes  %s",
				s.class,
				if s.enabled == json.null then "-" elseif s.enabled then "enabled" else "disabled",
				if s.source_length ~= json.null then tostring(s.source_length) else "?",
				s.path
			)
		)
		if s.source then
			-- One output line per source line; inspect.luau escapes control
			-- characters (tabs show as \x09).
			for line in string.gmatch(s.source .. "\n", "([^\n]*)\n") do
				table.insert(text, "  | " .. line)
			end
		end
	end
	return {
		status = if total == 0 then "empty" else "ok",
		result = {
			script_count = total,
			by_class = byClass,
			source_shown = show,
			truncated = truncated,
			scripts = list,
		},
		text = text,
	}
end
