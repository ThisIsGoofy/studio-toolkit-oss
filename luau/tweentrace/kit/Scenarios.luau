--!nonstrict
--[[
TweenTrace feasibility scenarios (data only).

Plain Luau tables, no engine types, so the same file loads in Roblox (as a
ModuleScript) and in Lune (offline tests). The runner turns them into
instances and tweens.

Value notation:
  UDim2 properties (Position, Size):  {xScale, xOffset, yScale, yOffset}
  number properties (BackgroundTransparency, Rotation): a number
  boolean properties (Visible, Enabled): a boolean
Only offsets are animated for Position and Size, so value errors are in px.

Scenario fields:
  id        unique, [a-z0-9_.]
  group     one of Scenarios.GROUPS
  label     short neutral description
  objects   { name, class ("Frame"), parent (object name or nil = the
              ScreenGui), props = {...}, uiScale = number? }
  tweens    { id, object, property, from (nil = current value), to, duration,
              style, direction, delay, start (seconds after the scenario's
              recorder start), repeatCount?, reverses?, expect (boolean:
              runner emits engine-computed expected values for this tween) }
  track     { object, props = {...} }  (props may include EffectiveVisible,
              AbsolutePosition, AbsoluteSize)
  actions   { at (seconds after recorder start), kind, ... } where kind is
              cancel {tween} | busy {ms} | jitter {duration, minMs, maxMs,
              seed} | setVisible {object, value} | setEnabled {value}
  settle    seconds to keep recording after the last tween/action ends
  maxRows   recorder cap (default 200000)
  recorder  "full" (default) or "off" (overhead baseline: the recorder is
            not created or bound at all; only the runner's minimal frame
            timer runs)
  frameTimer  true: the runner also runs its minimal frame timer (all
            overhead scenarios, so baseline and loaded runs are timed alike)
  checks    optional analyzer hints, e.g. {absScaleOf = {object, factor}}
]]

local Scenarios = {}

Scenarios.VERSION = 1
Scenarios.GROUPS = {
	"durations",
	"easing",
	"properties",
	"interrupted",
	"overlapping",
	"variable_frame_time",
	"dropped_frames",
	"visibility",
	"nested_uiscale",
	"memory_cap",
	"overhead",
}

local BOX_SIZE = { 0, 100, 0, 100 }
local BOX_POS = { 0, 100, 0, 200 }

local function box(name: string, extra: { [string]: any }?)
	local props = { Position = table.clone(BOX_POS), Size = table.clone(BOX_SIZE), BackgroundTransparency = 0, Rotation = 0 }
	if extra then
		for k, v in extra do
			props[k] = v
		end
	end
	return { name = name, class = "Frame", props = props }
end

local list = {}
local function add(s)
	s.settle = s.settle or 0.4
	s.actions = s.actions or {}
	s.recorder = s.recorder or "full"
	table.insert(list, s)
end

-- 1. Durations -------------------------------------------------------------
for _, d in { 0.10, 0.25, 0.50, 1.00 } do
	local tag = string.format("%.2f", d)
	add({
		id = "durations.linear_" .. tag,
		group = "durations",
		label = "Linear Position tween, " .. tag .. " s",
		objects = { box("Box") },
		tweens = {
			{ id = "t1", object = "Box", property = "Position", from = { 0, 100, 0, 200 }, to = { 0, 500, 0, 200 }, duration = d, style = "Linear", direction = "In", delay = 0, start = 0.25, expect = true },
		},
		track = { { object = "Box", props = { "Position", "AbsolutePosition" } } },
	})
end
add({
	id = "durations.linear_0.50_delay_0.20",
	group = "durations",
	label = "Linear Position tween, 0.50 s after a 0.20 s TweenInfo delay",
	objects = { box("Box") },
	tweens = {
		{ id = "t1", object = "Box", property = "Position", from = { 0, 100, 0, 200 }, to = { 0, 500, 0, 200 }, duration = 0.5, style = "Linear", direction = "In", delay = 0.2, start = 0.25, expect = true },
	},
	track = { { object = "Box", props = { "Position", "AbsolutePosition" } } },
})

-- 2. Easing styles ---------------------------------------------------------
Scenarios.EASING_STYLES = { "Linear", "Quad", "Cubic", "Back", "Bounce", "Elastic", "Sine" }
Scenarios.EASING_DIRECTIONS = { "In", "Out", "InOut" }
for _, style in Scenarios.EASING_STYLES do
	for _, dir in Scenarios.EASING_DIRECTIONS do
		add({
			id = "easing." .. string.lower(style) .. "_" .. string.lower(dir),
			group = "easing",
			label = style .. " " .. dir .. " Size tween, 0.5 s",
			objects = { box("Box") },
			tweens = {
				{ id = "t1", object = "Box", property = "Size", from = { 0, 100, 0, 100 }, to = { 0, 300, 0, 200 }, duration = 0.5, style = style, direction = dir, delay = 0, start = 0.25, expect = true },
			},
			track = { { object = "Box", props = { "Size", "AbsoluteSize" } } },
		})
	end
end

-- 3. Properties ------------------------------------------------------------
local propCases = {
	{ "position", "Position", { 0, 100, 0, 200 }, { 0, 400, 0, 260 } },
	{ "size", "Size", { 0, 100, 0, 100 }, { 0, 260, 0, 180 } },
	{ "background_transparency", "BackgroundTransparency", 0, 0.8 },
	{ "rotation", "Rotation", 0, 90 },
}
for _, c in propCases do
	add({
		id = "properties." .. c[1],
		group = "properties",
		label = c[2] .. " tween, Quad Out 0.4 s",
		objects = { box("Box") },
		tweens = {
			{ id = "t1", object = "Box", property = c[2], from = c[3], to = c[4], duration = 0.4, style = "Quad", direction = "Out", delay = 0, start = 0.25, expect = true },
		},
		track = { { object = "Box", props = { c[2] } } },
	})
end

-- 4. Interrupted -----------------------------------------------------------
add({
	id = "interrupted.cancel",
	group = "interrupted",
	label = "1.0 s Linear Position tween cancelled after about 0.4 s",
	objects = { box("Box") },
	tweens = {
		{ id = "t1", object = "Box", property = "Position", from = { 0, 100, 0, 200 }, to = { 0, 600, 0, 200 }, duration = 1.0, style = "Linear", direction = "In", delay = 0, start = 0.25, expect = true },
	},
	actions = { { at = 0.65, kind = "cancel", tween = "t1" } },
	track = { { object = "Box", props = { "Position" } } },
	settle = 0.6,
})
add({
	id = "interrupted.override",
	group = "interrupted",
	label = "1.0 s Position tween replaced after 0.4 s by a second tween on the same property",
	objects = { box("Box") },
	tweens = {
		{ id = "t1", object = "Box", property = "Position", from = { 0, 100, 0, 200 }, to = { 0, 600, 0, 200 }, duration = 1.0, style = "Linear", direction = "In", delay = 0, start = 0.25, expect = true },
		{ id = "t2", object = "Box", property = "Position", from = nil, to = { 0, 150, 0, 300 }, duration = 0.5, style = "Quad", direction = "Out", delay = 0, start = 0.65, expect = true },
	},
	track = { { object = "Box", props = { "Position" } } },
	settle = 0.8,
})

-- 5. Overlapping -----------------------------------------------------------
add({
	id = "overlapping.two_properties",
	group = "overlapping",
	label = "Position and BackgroundTransparency tweens on one object at once",
	objects = { box("Box") },
	tweens = {
		{ id = "t1", object = "Box", property = "Position", from = { 0, 100, 0, 200 }, to = { 0, 500, 0, 200 }, duration = 0.6, style = "Sine", direction = "InOut", delay = 0, start = 0.25, expect = true },
		{ id = "t2", object = "Box", property = "BackgroundTransparency", from = 0, to = 0.7, duration = 0.4, style = "Linear", direction = "In", delay = 0.1, start = 0.25, expect = true },
	},
	track = { { object = "Box", props = { "Position", "BackgroundTransparency" } } },
})
add({
	id = "overlapping.two_objects",
	group = "overlapping",
	label = "Two objects tweened at the same time",
	objects = { box("BoxA"), box("BoxB", { Position = { 0, 100, 0, 350 } }) },
	tweens = {
		{ id = "t1", object = "BoxA", property = "Position", from = { 0, 100, 0, 200 }, to = { 0, 500, 0, 200 }, duration = 0.5, style = "Linear", direction = "In", delay = 0, start = 0.25, expect = true },
		{ id = "t2", object = "BoxB", property = "Position", from = { 0, 100, 0, 350 }, to = { 0, 500, 0, 350 }, duration = 0.5, style = "Cubic", direction = "Out", delay = 0, start = 0.25, expect = true },
	},
	track = { { object = "BoxA", props = { "Position" } }, { object = "BoxB", props = { "Position" } } },
})

-- 6. Variable frame time ---------------------------------------------------
add({
	id = "variable_frame_time.jitter_5_40ms",
	group = "variable_frame_time",
	label = "1.0 s Linear tween while frames are slowed by 5-40 ms busy-waits (seed 12345)",
	objects = { box("Box") },
	tweens = {
		{ id = "t1", object = "Box", property = "Position", from = { 0, 100, 0, 200 }, to = { 0, 600, 0, 200 }, duration = 1.0, style = "Linear", direction = "In", delay = 0, start = 0.25, expect = true },
	},
	actions = { { at = 0.25, kind = "jitter", duration = 1.0, minMs = 5, maxMs = 40, seed = 12345 } },
	track = { { object = "Box", props = { "Position" } } },
})

-- 7. Dropped frames --------------------------------------------------------
add({
	id = "dropped_frames.busy_200ms",
	group = "dropped_frames",
	label = "1.0 s Linear tween with one 200 ms busy-wait in the middle",
	objects = { box("Box") },
	tweens = {
		{ id = "t1", object = "Box", property = "Position", from = { 0, 100, 0, 200 }, to = { 0, 600, 0, 200 }, duration = 1.0, style = "Linear", direction = "In", delay = 0, start = 0.25, expect = true },
	},
	actions = { { at = 0.75, kind = "busy", ms = 200 } },
	track = { { object = "Box", props = { "Position" } } },
})

-- 8. Visibility ------------------------------------------------------------
add({
	id = "visibility.toggles",
	group = "visibility",
	label = "Visible toggled on the object and its parent, ScreenGui disabled for 0.2 s, during a tween",
	objects = {
		{ name = "Holder", class = "Frame", props = { Position = { 0, 50, 0, 150 }, Size = { 0, 700, 0, 300 }, BackgroundTransparency = 0.5 } },
		{ name = "Box", class = "Frame", parent = "Holder", props = { Position = { 0, 20, 0, 20 }, Size = { 0, 100, 0, 100 } } },
	},
	tweens = {
		{ id = "t1", object = "Box", property = "Position", from = { 0, 20, 0, 20 }, to = { 0, 520, 0, 20 }, duration = 1.0, style = "Linear", direction = "In", delay = 0, start = 0.2, expect = true },
	},
	actions = {
		{ at = 0.30, kind = "setVisible", object = "Box", value = false },
		{ at = 0.45, kind = "setVisible", object = "Box", value = true },
		{ at = 0.55, kind = "setVisible", object = "Holder", value = false },
		{ at = 0.70, kind = "setVisible", object = "Holder", value = true },
		{ at = 0.80, kind = "setEnabled", value = false },
		{ at = 1.00, kind = "setEnabled", value = true },
	},
	track = { { object = "Box", props = { "Position", "Visible", "EffectiveVisible" } }, { object = "Holder", props = { "Visible" } } },
})

-- 9. Nested UIScale --------------------------------------------------------
add({
	id = "nested_uiscale.product_1_5",
	group = "nested_uiscale",
	label = "Size tween inside frames with UIScale 2.0, 0.5 and 1.5 (product 1.5)",
	objects = {
		{ name = "Outer", class = "Frame", props = { Position = { 0, 20, 0, 20 }, Size = { 0, 400, 0, 300 }, BackgroundTransparency = 1 }, uiScale = 2.0 },
		{ name = "Middle", class = "Frame", parent = "Outer", props = { Position = { 0, 0, 0, 0 }, Size = { 0, 400, 0, 300 }, BackgroundTransparency = 1 }, uiScale = 0.5 },
		{ name = "Inner", class = "Frame", parent = "Middle", props = { Position = { 0, 0, 0, 0 }, Size = { 0, 400, 0, 300 }, BackgroundTransparency = 1 }, uiScale = 1.5 },
		{ name = "Box", class = "Frame", parent = "Inner", props = { Position = { 0, 10, 0, 10 }, Size = { 0, 100, 0, 100 } } },
	},
	tweens = {
		{ id = "t1", object = "Box", property = "Size", from = { 0, 100, 0, 100 }, to = { 0, 200, 0, 160 }, duration = 0.5, style = "Quad", direction = "Out", delay = 0, start = 0.25, expect = true },
	},
	track = { { object = "Box", props = { "Size", "AbsoluteSize", "AbsolutePosition" } } },
	checks = { absScaleOf = { object = "Box", property = "Size", factor = 1.5 } },
})

add({
	id = "nested_uiscale.product_1_0",
	group = "nested_uiscale",
	label = "Size tween inside frames with UIScale 2.0 and 0.5 (product exactly 1.0)",
	objects = {
		{ name = "Outer", class = "Frame", props = { Position = { 0, 20, 0, 20 }, Size = { 0, 400, 0, 300 }, BackgroundTransparency = 1 }, uiScale = 2.0 },
		{ name = "Middle", class = "Frame", parent = "Outer", props = { Position = { 0, 0, 0, 0 }, Size = { 0, 400, 0, 300 }, BackgroundTransparency = 1 }, uiScale = 0.5 },
		{ name = "Box", class = "Frame", parent = "Middle", props = { Position = { 0, 10, 0, 10 }, Size = { 0, 100, 0, 100 } } },
	},
	tweens = {
		{ id = "t1", object = "Box", property = "Size", from = { 0, 100, 0, 100 }, to = { 0, 200, 0, 160 }, duration = 0.5, style = "Quad", direction = "Out", delay = 0, start = 0.25, expect = true },
	},
	track = { { object = "Box", props = { "Size", "AbsoluteSize", "AbsolutePosition" } } },
	checks = { absScaleOf = { object = "Box", property = "Size", factor = 1.0 } },
})

-- 10. Memory cap -----------------------------------------------------------
do
	local objects, tweens, track = {}, {}, {}
	for i = 1, 10 do
		local name = string.format("Cell%02d", i)
		local y = 20 + i * 40
		table.insert(objects, box(name, { Position = { 0, 20, 0, y }, Size = { 0, 30, 0, 30 } }))
		table.insert(tweens, { id = "p" .. i, object = name, property = "Position", from = { 0, 20, 0, y }, to = { 0, 420, 0, y }, duration = 2.0, style = "Linear", direction = "In", delay = 0, start = 0.1, expect = false })
		table.insert(tweens, { id = "s" .. i, object = name, property = "Size", from = { 0, 30, 0, 30 }, to = { 0, 60, 0, 36 }, duration = 2.0, style = "Linear", direction = "In", delay = 0, start = 0.1, expect = false })
		table.insert(tweens, { id = "b" .. i, object = name, property = "BackgroundTransparency", from = 0, to = 0.9, duration = 2.0, style = "Linear", direction = "In", delay = 0, start = 0.1, expect = false })
		table.insert(tweens, { id = "r" .. i, object = name, property = "Rotation", from = 0, to = 180, duration = 2.0, style = "Linear", direction = "In", delay = 0, start = 0.1, expect = false })
		table.insert(track, { object = name, props = { "Position", "Size", "BackgroundTransparency", "Rotation", "AbsolutePosition" } })
	end
	add({
		id = "memory_cap.rows_500_props_50",
		group = "memory_cap",
		label = "maxRows 500 with 50 changing tracked properties: overflow must trigger",
		objects = objects,
		tweens = tweens,
		track = track,
		maxRows = 500,
		settle = 0.2,
	})
end

-- 11. Overhead -------------------------------------------------------------
do
	local OBJECTS = 200
	local function overheadObjects()
		local objects, tweens = {}, {}
		for i = 1, OBJECTS do
			local name = string.format("Dot%03d", i)
			local col, row = (i - 1) % 20, (i - 1) // 20
			local x, y = 10 + col * 30, 60 + row * 30
			table.insert(objects, box(name, { Position = { 0, x, 0, y }, Size = { 0, 20, 0, 20 } }))
			table.insert(tweens, {
				id = "d" .. i,
				object = name,
				property = "Position",
				from = { 0, x, 0, y },
				to = { 0, x + 15, 0, y + 10 },
				duration = 0.5 + (i % 5) * 0.1,
				style = "Sine",
				direction = "InOut",
				delay = 0,
				start = 0.1,
				repeatCount = -1,
				reverses = true,
				expect = false,
			})
		end
		return objects, tweens
	end
	local function trackFirst(n: number)
		-- n tracked properties: Position on the first n objects
		local track = {}
		for i = 1, n do
			table.insert(track, { object = string.format("Dot%03d", i), props = { "Position" } })
		end
		return track
	end
	local cases = { { "baseline", 0 }, { "props_10", 10 }, { "props_50", 50 }, { "props_200", 200 } }
	for _, c in cases do
		local objects, tweens = overheadObjects()
		add({
			id = "overhead." .. c[1],
			group = "overhead",
			label = if c[2] == 0
				then "200 objects animating for 5 s, recorder frames only (baseline)"
				else string.format("200 objects animating for 5 s, %d tracked properties", c[2]),
			objects = objects,
			tweens = tweens,
			track = trackFirst(c[2]),
			recorder = if c[2] == 0 then "off" else "full",
			frameTimer = true,
			runFor = 5.0,
			settle = 0,
			checks = { overhead = { tracked = c[2], baseline = "overhead.baseline" } },
		})
	end
end

Scenarios.list = list

Scenarios.byId = {}
for _, s in list do
	assert(Scenarios.byId[s.id] == nil, "duplicate scenario id " .. s.id)
	Scenarios.byId[s.id] = s
end

-- A shorter set to repeat in the device emulator / on a phone.
Scenarios.representative = {
	"durations.linear_0.25",
	"durations.linear_1.00",
	"easing.quad_out",
	"easing.back_inout",
	"easing.elastic_out",
	"properties.rotation",
	"interrupted.cancel",
	"variable_frame_time.jitter_5_40ms",
	"dropped_frames.busy_200ms",
	"nested_uiscale.product_1_5",
	"nested_uiscale.product_1_0",
	"overhead.baseline",
	"overhead.props_50",
}

-- Seconds from recorder start to the end of the scenario.
function Scenarios.endTime(s): number
	local last = s.runFor or 0
	for _, tw in s.tweens do
		if not tw.repeatCount or tw.repeatCount >= 0 then
			local reps = (tw.repeatCount or 0) + 1
			local one = tw.duration * (if tw.reverses then 2 else 1) + (tw.delay or 0)
			last = math.max(last, tw.start + one * reps)
		end
	end
	for _, a in s.actions do
		local e = a.at + (a.duration or 0) + (a.ms or 0) / 1000
		last = math.max(last, e)
	end
	return last + (s.settle or 0)
end

-- Selects scenarios: "all", "representative", or a comma list of group names
-- and/or scenario ids.
function Scenarios.select(spec: string?)
	local sel = spec or "all"
	if sel == "all" then
		return list
	end
	local want = {}
	for item in string.gmatch(sel, "[^,%s]+") do
		if item == "representative" then
			for _, id in Scenarios.representative do
				want[id] = true
			end
		else
			want[item] = true
		end
	end
	local out = {}
	for _, s in list do
		if want[s.id] or want[s.group] then
			table.insert(out, s)
		end
	end
	return out
end

return Scenarios
