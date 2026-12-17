--!strict
-- `gui`: ScreenGui / SurfaceGui / BillboardGui trees with layout properties.

local json = require("../json")
local read = require("../read")
local walk = require("../walk")

local N = json.N

local ROOT_CLASSES = { ScreenGui = true, SurfaceGui = true, BillboardGui = true }

local function udim2(v: any)
	if typeof(v) ~= "UDim2" then
		return nil
	end
	return {
		x = { scale = v.X.Scale, offset = v.X.Offset },
		y = { scale = v.Y.Scale, offset = v.Y.Offset },
	}
end

local function vec2(v: any)
	if typeof(v) ~= "Vector2" then
		return nil
	end
	return json.array({ v.X, v.Y })
end

local function modifiers(inst: any)
	local out = json.array()
	for _, c in inst:GetChildren() do
		if c:IsA("UIComponent") then
			table.insert(out, { name = c.Name, class = c.ClassName })
		end
	end
	return out
end

return function(ctx: any)
	local warn = ctx.warn
	local limit = ctx.opts.limit
	local guis = json.array()
	local objectsTotal, objectsListed = 0, 0
	-- Find the layer collectors first.
	local found = {}
	walk.preorder(ctx.starts, nil, function(node)
		if ROOT_CLASSES[node.inst.ClassName] then
			table.insert(found, node)
		end
		return
	end, ctx.cap)
	local text = {}
	local guisListed = 0
	for _, g in found do
		if limit and guisListed >= limit then
			break
		end
		guisListed += 1
		local enabled = read.prop(g.inst, "Enabled", warn, g.path)
		local objects = json.array()
		local entry = {
			name = g.inst.Name,
			class = g.inst.ClassName,
			path = g.path,
			enabled = N(enabled),
			modifiers = modifiers(g.inst),
			objects = objects,
		}
		table.insert(guis, entry)
		table.insert(text, string.format("%s [%s]%s", g.path, g.inst.ClassName, if enabled == false then " (disabled)" else ""))
		walk.preorder({ g }, nil, function(node)
			local inst = node.inst
			if node.depth == 0 then
				return -- the layer collector itself
			end
			if ROOT_CLASSES[inst.ClassName] then
				return false -- listed as its own gui
			end
			if not inst:IsA("GuiObject") then
				return
			end
			objectsTotal += 1
			if limit and objectsListed >= limit then
				return
			end
			objectsListed += 1
			local p = node.path
			local o = {
				name = inst.Name,
				class = inst.ClassName,
				path = p,
				depth = node.depth,
				position = N(udim2((read.prop(inst, "Position", warn, p)))),
				size = N(udim2((read.prop(inst, "Size", warn, p)))),
				anchor_point = N(vec2((read.prop(inst, "AnchorPoint", warn, p)))),
				visible = N((read.prop(inst, "Visible", warn, p))),
				z_index = N((read.prop(inst, "ZIndex", warn, p))),
				layout_order = N((read.prop(inst, "LayoutOrder", warn, p))),
				modifiers = modifiers(inst),
			}
			table.insert(objects, o)
			local mods = {}
			for _, m in o.modifiers do
				table.insert(mods, m.class)
			end
			table.insert(
				text,
				string.format(
					"%s%s [%s]%s%s",
					string.rep("  ", node.depth),
					inst.Name,
					inst.ClassName,
					if o.visible == false then " hidden" else "",
					if #mods > 0 then " {" .. table.concat(mods, ",") .. "}" else ""
				)
			)
			return
		end, ctx.cap)
	end
	local truncated = objectsListed < objectsTotal or guisListed < #found
	if truncated then
		warn:add(
			"LIMIT_REACHED",
			string.format("--limit %d reached; %d of %d guis and %d of %d gui objects listed", limit, guisListed, #found, objectsListed, objectsTotal)
		)
	end
	return {
		status = if #found == 0 then "empty" else "ok",
		result = {
			gui_count = #found,
			guis_listed = #guis,
			object_count = objectsTotal,
			objects_listed = objectsListed,
			truncated = truncated,
			guis = guis,
		},
		text = text,
	}
end
