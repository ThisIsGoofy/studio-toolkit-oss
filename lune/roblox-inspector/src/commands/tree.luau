--!strict
-- `tree`: hierarchy of {name, class, path, path_elided, depth,
-- children_count}, flat in pre-order (a flat list cannot hit JSON nesting
-- limits on deep files).

local json = require("../json")
local text = require("../text")
local walk = require("../walk")

return function(ctx: any)
	local maxDepth = ctx.opts.max_depth or 6
	local limit = ctx.opts.limit
	local nodes = json.array()
	local total = 0
	local truncatedByDepth = 0
	local truncated = false
	walk.preorder(ctx.starts, maxDepth, function(node)
		total += 1
		local kids = #node.inst:GetChildren()
		if node.depth == maxDepth and kids > 0 then
			truncatedByDepth += 1
		end
		if limit and #nodes >= limit then
			truncated = true
			return
		end
		table.insert(nodes, {
			name = node.inst.Name,
			class = node.inst.ClassName,
			path = node.path,
			path_elided = node.path_elided,
			depth = node.depth,
			children_count = kids,
		})
		return
	end, ctx.cap)
	if truncated then
		ctx.warn:add("LIMIT_REACHED", string.format("--limit %d reached; %d of %d nodes listed", limit, #nodes, total))
	end
	local lines = {}
	for _, n in nodes do
		table.insert(
			lines,
			string.rep("  ", n.depth)
				.. text.clean(n.name)
				.. " ["
				.. n.class
				.. "]"
				.. (if n.children_count > 0 then " (" .. n.children_count .. ")" else "")
		)
	end
	return {
		status = "ok",
		result = {
			max_depth = maxDepth,
			nodes_examined = total,
			nodes_listed = #nodes,
			truncated = truncated,
			nodes_with_children_beyond_max_depth = truncatedByDepth,
			nodes = nodes,
		},
		text = lines,
	}
end
