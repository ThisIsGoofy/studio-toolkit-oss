--!strict
-- Iterative depth-first traversal (no recursion, so deep hierarchies
-- cannot overflow the call stack). Children keep their file order.
--
-- Path strings are capped so output stays linear in the number of nodes:
-- while a node's full path fits in `cap` bytes it is printed whole; past
-- that, the path is the longest ancestor prefix that fit, then an elision
-- segment '\~N' (N segments omitted), then the last TAIL segments.
-- cap = 0 means never elide. `path_elided` says which is which.

local paths = require("./paths")

local TAIL = 2
local DEFAULT_CAP = 1024

local walk = {}
walk.DEFAULT_CAP = DEFAULT_CAP

export type Node = {
	inst: any,
	path: string,
	path_elided: boolean,
	depth: number, -- relative to the walk's starts
	segs: number, -- segments in the full path
	parent: number, -- index in the walk's output (0 = a start)
	esc: string,
	over: boolean, -- an ancestor-or-self path exceeded the cap
	prefix: string,
	prefixSegs: number,
	up: Node?,
}

-- A start node for a walk. `segs` is the number of segments in `path`.
function walk.start(inst: any, path: string, segs: number?): Node
	local n = segs or 1
	return {
		inst = inst,
		path = path,
		path_elided = false,
		depth = 0,
		segs = n,
		parent = 0,
		esc = paths.escape(inst.Name),
		over = false,
		prefix = path,
		prefixSegs = n,
		up = nil,
	}
end

local function child(parent: Node, inst: any, idx: number, cap: number): Node
	local esc = paths.escape(inst.Name)
	local segs = parent.segs + 1
	local node: Node = {
		inst = inst,
		path = "",
		path_elided = false,
		depth = parent.depth + 1,
		segs = segs,
		parent = idx,
		esc = esc,
		over = false,
		prefix = "",
		prefixSegs = 0,
		up = parent,
	}
	if not parent.over and (cap <= 0 or #parent.path + 1 + #esc <= cap) then
		node.path = parent.path .. "." .. esc
		node.prefix = node.path
		node.prefixSegs = segs
		return node
	end
	node.over = true
	if parent.over then
		node.prefix = parent.prefix
		node.prefixSegs = parent.prefixSegs
	else
		node.prefix = parent.path
		node.prefixSegs = parent.segs
	end
	local after = segs - node.prefixSegs
	local t = math.min(TAIL, after)
	local tail = table.create(t)
	local n: Node? = node
	for i = t, 1, -1 do
		tail[i] = (n :: Node).esc
		n = (n :: Node).up
	end
	local omitted = after - t
	node.path_elided = omitted > 0
	node.path = node.prefix
		.. (if omitted > 0 then "." .. paths.elision(omitted) else "")
		.. "."
		.. table.concat(tail, ".")
	return node
end

-- Pre-order list of nodes under (and including) the given starts.
-- Starts are Nodes (walk.start, or nodes from an earlier walk, which keeps
-- their path state). visit(node, index) may return false to skip children.
function walk.preorder(starts: { any }, maxDepth: number?, visit: ((Node, number) -> boolean?)?, cap: number?): { Node }
	local capN = cap or DEFAULT_CAP
	local out: { Node } = {}
	local stack: { Node } = {}
	for i = #starts, 1, -1 do
		local copy = table.clone(starts[i])
		copy.depth = 0
		copy.parent = 0
		table.insert(stack, copy :: Node)
	end
	while #stack > 0 do
		local node = table.remove(stack) :: Node
		table.insert(out, node)
		local idx = #out
		local descend = true
		if visit then
			descend = visit(node, idx) ~= false
		end
		if descend and (maxDepth == nil or node.depth < maxDepth) then
			local kids = node.inst:GetChildren()
			for k = #kids, 1, -1 do
				table.insert(stack, child(node, kids[k], idx, capN))
			end
		end
	end
	return out
end

return walk
