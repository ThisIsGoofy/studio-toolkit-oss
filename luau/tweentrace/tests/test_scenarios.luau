--!nonstrict
-- The scenario table is well-formed data and covers the 11 required groups.
local Scenarios = require("../kit/Scenarios")
local A = require("./_assert")

local T = {}

local function group(g)
	local out = {}
	for _, s in Scenarios.list do
		if s.group == g then
			table.insert(out, s)
		end
	end
	return out
end

T.all_groups_present = function()
	A.eq(#Scenarios.GROUPS, 11)
	for _, g in Scenarios.GROUPS do
		A.truthy(#group(g) > 0, "group " .. g)
	end
end

T.fields_valid = function()
	local styles = { Linear = true, Quad = true, Cubic = true, Back = true, Bounce = true, Elastic = true, Sine = true }
	local dirs = { In = true, Out = true, InOut = true }
	for _, s in Scenarios.list do
		A.truthy(string.match(s.id, "^[a-z0-9_%.]+$"), "id charset " .. s.id)
		A.truthy(type(s.label) == "string" and #s.label > 0, "label")
		local objs = {}
		for _, o in s.objects do
			A.truthy(objs[o.name] == nil, "unique object " .. o.name)
			A.truthy(o.parent == nil or objs[o.parent] ~= nil, "parent declared first: " .. o.name)
			objs[o.name] = o
		end
		local tids = {}
		for _, tw in s.tweens do
			A.truthy(objs[tw.object], "tween object exists " .. s.id)
			A.truthy(styles[tw.style] and dirs[tw.direction], "style/direction " .. s.id)
			A.truthy(tw.duration > 0 and tw.delay >= 0 and tw.start >= 0, "timing " .. s.id)
			A.truthy(type(tw.expect) == "boolean", "expect flag " .. s.id)
			tids[tw.id] = true
		end
		for _, a in s.actions do
			if a.kind == "cancel" then
				A.truthy(tids[a.tween], "cancel target " .. s.id)
			elseif a.kind == "setVisible" then
				A.truthy(objs[a.object], "setVisible target " .. s.id)
			end
		end
		for _, t in s.track do
			A.truthy(objs[t.object] and #t.props > 0, "track " .. s.id)
		end
		A.truthy(Scenarios.endTime(s) > 0, "end time " .. s.id)
	end
	for _, id in Scenarios.representative do
		A.truthy(Scenarios.byId[id], "representative id exists: " .. id)
	end
end

T.required_contents = function()
	local d = {}
	for _, s in group("durations") do
		if s.tweens[1].delay == 0 then
			table.insert(d, s.tweens[1].duration)
			A.eq(s.tweens[1].style, "Linear"); A.eq(s.tweens[1].property, "Position")
		end
	end
	table.sort(d)
	A.eq(#d, 4); A.eq(d[1], 0.10); A.eq(d[2], 0.25); A.eq(d[3], 0.50); A.eq(d[4], 1.00)
	A.eq(#group("easing"), 21, "7 styles x 3 directions")
	for _, s in group("easing") do
		A.eq(s.tweens[1].duration, 0.5); A.eq(s.tweens[1].property, "Size")
	end
	local props = {}
	for _, s in group("properties") do
		local tw = s.tweens[1]
		A.eq(tw.style, "Quad"); A.eq(tw.direction, "Out"); A.eq(tw.duration, 0.4)
		props[tw.property] = true
	end
	for _, p in { "Position", "Size", "BackgroundTransparency", "Rotation" } do
		A.truthy(props[p], "property " .. p)
	end
	local cap = Scenarios.byId["memory_cap.rows_500_props_50"]
	A.eq(cap.maxRows, 500)
	local n = 0
	for _, t in cap.track do n += #t.props end
	A.eq(n, 50, "50 tracked properties")
	local tracked = {}
	for _, s in group("overhead") do
		local m = 0
		for _, t in s.track do m += #t.props end
		tracked[m] = true
		A.eq(#s.objects, 200)
		A.eq(s.runFor, 5.0)
	end
	A.truthy(tracked[0] and tracked[10] and tracked[50] and tracked[200], "baseline + 10/50/200")
	local jit = Scenarios.byId["variable_frame_time.jitter_5_40ms"].actions[1]
	A.eq(jit.minMs, 5); A.eq(jit.maxMs, 40); A.truthy(jit.seed ~= nil)
	local drop = Scenarios.byId["dropped_frames.busy_200ms"].actions[1]
	A.eq(drop.ms, 200)
	-- review fix 6: both nested cases, one with product exactly 1.0
	for id, want in { ["nested_uiscale.product_1_5"] = 1.5, ["nested_uiscale.product_1_0"] = 1.0 } do
		local ui = Scenarios.byId[id]
		A.truthy(ui, id)
		local prod, n = 1, 0
		for _, o in ui.objects do
			if o.uiScale then
				prod *= o.uiScale
				n += 1
			end
		end
		A.eq(prod, want, id .. " product")
		A.eq(ui.checks.absScaleOf.factor, prod, id .. " check factor")
		A.truthy(n >= 2, id .. " nested")
	end
	-- review fix 7: the baseline runs with the recorder off, every overhead
	-- scenario runs the same minimal frame timer
	for _, s in group("overhead") do
		A.eq(s.frameTimer, true, s.id .. " frame timer")
		local tracked = 0
		for _, t in s.track do tracked += #t.props end
		A.eq(s.recorder, if tracked == 0 then "off" else "full", s.id .. " recorder mode")
	end
end

T.select = function()
	A.eq(#Scenarios.select("all"), #Scenarios.list)
	A.eq(#Scenarios.select("easing"), 21)
	A.eq(#Scenarios.select("durations,interrupted.cancel"), 6)
	A.eq(#Scenarios.select("representative"), #Scenarios.representative)
end

return T
