--!strict
-- `bounds`: rotation-aware axis-aligned boxes.
-- Per BasePart: the 8 world corners of CFrame * (+-Size/2), computed with the
-- rotation matrix from CFrame:GetComponents(), then min and max.
-- Per Model / Folder (and the start instance): the union of descendant parts.

local json = require("../json")
local read = require("../read")
local walk = require("../walk")

local SIGNS = { -1, 1 }

local function finite(x: number): boolean
	return x == x and x ~= math.huge and x ~= -math.huge
end

-- Returns {minx,miny,minz,maxx,maxy,maxz} or nil and a reason.
local function partBox(cf: any, size: any): ({ number }?, string?)
	local x, y, z, r00, r01, r02, r10, r11, r12, r20, r21, r22 = cf:GetComponents()
	local comps = { x, y, z, r00, r01, r02, r10, r11, r12, r20, r21, r22, size.X, size.Y, size.Z }
	for _, c in comps do
		if not finite(c) then
			return nil, "non-finite CFrame or Size component"
		end
	end
	local hx, hy, hz = size.X / 2, size.Y / 2, size.Z / 2
	local b = { math.huge, math.huge, math.huge, -math.huge, -math.huge, -math.huge }
	for _, sx in SIGNS do
		for _, sy in SIGNS do
			for _, sz in SIGNS do
				local lx, ly, lz = sx * hx, sy * hy, sz * hz
				local wx = x + r00 * lx + r01 * ly + r02 * lz
				local wy = y + r10 * lx + r11 * ly + r12 * lz
				local wz = z + r20 * lx + r21 * ly + r22 * lz
				if wx < b[1] then b[1] = wx end
				if wy < b[2] then b[2] = wy end
				if wz < b[3] then b[3] = wz end
				if wx > b[4] then b[4] = wx end
				if wy > b[5] then b[5] = wy end
				if wz > b[6] then b[6] = wz end
			end
		end
	end
	return b, nil
end

local function merge(into: { number }, b: { number })
	for i = 1, 3 do
		if b[i] < into[i] then
			into[i] = b[i]
		end
	end
	for i = 4, 6 do
		if b[i] > into[i] then
			into[i] = b[i]
		end
	end
end

local function entry(path: string, class: string, b: { number }?, n: number)
	if not b or n == 0 then
		return { path = path, class = class, min = json.null, max = json.null, size = json.null, parts = 0 }
	end
	return {
		path = path,
		class = class,
		min = json.array({ b[1], b[2], b[3] }),
		max = json.array({ b[4], b[5], b[6] }),
		size = json.array({ b[4] - b[1], b[5] - b[2], b[6] - b[3] }),
		parts = n,
	}
end

return function(ctx: any)
	local limit = ctx.opts.limit
	local nodes = walk.preorder(ctx.starts, nil, nil, ctx.cap)
	-- Per-node accumulated union and part count (bottom-up pass).
	local acc: { { number }? } = table.create(#nodes)
	local count: { number } = table.create(#nodes, 0)
	local partEntries = json.array()
	local partsTotal, skipped, terrain = 0, 0, 0
	local isContainer: { boolean } = table.create(#nodes, false)
	for i, node in nodes do
		local inst = node.inst
		if inst:IsA("Model") or inst:IsA("Folder") then
			isContainer[i] = true
		end
		if inst:IsA("BasePart") then
			if inst.ClassName == "Terrain" then
				terrain += 1
			else
				local cf, ok1 = read.prop(inst, "CFrame", ctx.warn, node.path)
				local size, ok2 = read.prop(inst, "Size", ctx.warn, node.path)
				if ok1 and ok2 then
					local b, why = partBox(cf, size)
					if b then
						partsTotal += 1
						acc[i] = b
						count[i] = 1
						if not limit or #partEntries < limit then
							table.insert(partEntries, entry(node.path, inst.ClassName, b, 1))
						end
					else
						skipped += 1
						ctx.warn:add("NON_FINITE_GEOMETRY", "part excluded from bounds: " .. tostring(why), node.path)
					end
				else
					skipped += 1
				end
			end
		end
	end
	-- Reverse pre-order visits children before parents.
	for i = #nodes, 1, -1 do
		local p = nodes[i].parent
		local b = acc[i]
		if p > 0 and b then
			local into = acc[p]
			if into == nil then
				into = { math.huge, math.huge, math.huge, -math.huge, -math.huge, -math.huge }
				acc[p] = into
			end
			-- A part keeps its own box in part_boxes (copied above); its slot here
			-- becomes the union of itself and its descendant parts.
			merge(into :: { number }, b)
			count[p] += count[i]
		end
	end
	-- --limit caps every list; the *_total counts still cover everything.
	local containers = json.array()
	local containersTotal = 0
	for i, node in nodes do
		if isContainer[i] and count[i] > 0 then
			containersTotal += 1
			if not limit or #containers < limit then
				table.insert(containers, entry(node.path, node.inst.ClassName, acc[i], count[i]))
			end
		end
	end
	local roots = json.array()
	local rootsTotal = 0
	local total = { math.huge, math.huge, math.huge, -math.huge, -math.huge, -math.huge }
	local totalN = 0
	for i, node in nodes do
		if node.parent == 0 then
			rootsTotal += 1
			if not limit or #roots < limit then
				table.insert(roots, entry(node.path, node.inst.ClassName, acc[i], count[i]))
			end
			if acc[i] and count[i] > 0 then
				merge(total, acc[i] :: { number })
				totalN += count[i]
			end
		end
	end
	local truncated = #partEntries < partsTotal or #containers < containersTotal or #roots < rootsTotal
	if truncated then
		ctx.warn:add(
			"LIMIT_REACHED",
			string.format(
				"--limit %d reached; listed %d of %d part boxes, %d of %d containers, %d of %d roots",
				limit, #partEntries, partsTotal, #containers, containersTotal, #roots, rootsTotal
			)
		)
	end
	local overall = entry(ctx.start_label, "", if totalN > 0 then total else nil, totalN)
	overall.class = nil
	local text = {}
	if totalN > 0 then
		table.insert(text, string.format("%s: %d part(s)", ctx.start_label, totalN))
		table.insert(text, string.format("  min  %.4f %.4f %.4f", total[1], total[2], total[3]))
		table.insert(text, string.format("  max  %.4f %.4f %.4f", total[4], total[5], total[6]))
		table.insert(text, string.format("  size %.4f %.4f %.4f", total[4] - total[1], total[5] - total[2], total[6] - total[3]))
		table.insert(text, string.format("  %d model/folder box(es), %d part box(es) listed", #containers, #partEntries))
	else
		table.insert(text, ctx.start_label .. ": no parts")
	end
	-- Non-finite parts were skipped: the result is incomplete (CONTRACTS
	-- "partial", exit 3), by the Lead's decision of 2026-12-16.
	local status = if skipped > 0 then "partial" elseif totalN == 0 then "empty" else "ok"
	return {
		status = status,
		result = {
			instances_examined = #nodes,
			part_boxes_total = partsTotal,
			containers_total = containersTotal,
			roots_total = rootsTotal,
			parts = totalN,
			parts_skipped = skipped,
			terrain_excluded = terrain,
			bounds = overall,
			roots = roots,
			containers = containers,
			part_boxes = partEntries,
			truncated = truncated,
		},
		text = text,
	}
end
