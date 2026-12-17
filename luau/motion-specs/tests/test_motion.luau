--!nonstrict
-- Motion runtime tests with a fake TweenService adapter (Lune).
local roblox = require("@lune/roblox")
local A = require("./_assert")
local Fake = require("./_fake")
local Motion = require("../src/Motion")

local UDim2, Color3 = roblox.UDim2, roblox.Color3

-- Token data in the shape `tig-motion compile` writes.
local function tokens()
	return {
		schema = "tig.motion-tokens/v0",
		name = "test-ui",
		motions = {
			["panel.open"] = {
				steps = {
					{ property = "Size", kind = "udim2", from = { 0, 0, 0, 0 }, to = { 0.5, 0, 0.4, 0 }, by = false, duration = 0.24, delay = 0, style = "Quad", direction = "Out", target = "self" },
					{ property = "BackgroundTransparency", kind = "number", from = { 1 }, to = { 0 }, by = false, duration = 0.12, delay = 0.04, style = "Sine", direction = "InOut", target = "self" },
				},
				stagger = { children = 0 },
			},
			["button.press"] = {
				steps = {
					{ property = "Size", kind = "udim2", to = { 0, -4, 0, -4 }, by = true, duration = 0.08, delay = 0, style = "Quad", direction = "Out", target = "self" },
					{ property = "Size", kind = "udim2", to = { 0, 4, 0, 4 }, by = true, duration = 0.12, delay = 0.08, style = "Back", direction = "Out", target = "self" },
				},
				stagger = { children = 0 },
			},
			["list.items_in"] = {
				steps = {
					{ property = "BackgroundTransparency", kind = "number", from = { 1 }, to = { 0 }, by = false, duration = 0.2, delay = 0.05, style = "Linear", direction = "In", target = "children" },
				},
				stagger = { children = 0.03 },
			},
			["tint.flash"] = {
				steps = {
					{ property = "BackgroundColor3", kind = "color3", to = { 0.5, 0, 0 }, by = true, duration = 0.1, delay = 0, style = "Linear", direction = "In", target = "self" },
				},
				stagger = { children = 0 },
			},
			["empty.children"] = {
				steps = {
					{ property = "BackgroundTransparency", kind = "number", to = { 0 }, by = false, duration = 0.1, delay = 0, style = "Linear", direction = "In", target = "children" },
				},
				stagger = { children = 0.05 },
			},
		},
	}
end

local function setup()
	local adapter = Fake.adapter()
	local motion = Motion.new(tokens(), adapter, { datatypes = Fake.datatypes })
	return motion, adapter
end

local T = {}

function T.play_creates_expected_tweeninfo()
	local motion, adapter = setup()
	local frame = Fake.instance("Panel", { Size = UDim2.new(1, 0, 1, 0), BackgroundTransparency = 0 })
	local h = motion:play("panel.open", frame)
	A.eq(#adapter.log.created, 2, "two steps, two tweens")
	local t1, t2 = adapter.log.created[1], adapter.log.created[2]
	A.eq(t1.info._fake, "TweenInfo", "info made by the adapter's tweenInfo")
	A.eq(t1.info.Time, 0.24, "step 1 duration")
	A.eq(t1.info.EasingStyle, "Quad", "step 1 style")
	A.eq(t1.info.EasingDirection, "Out", "step 1 direction")
	A.eq(t1.info.DelayTime, 0, "step 1 delay")
	A.eq(t1.info.RepeatCount, 0, "no repeat")
	A.eq(t1.info.Reverses, false, "no reverse")
	A.eq(t2.info.Time, 0.12, "step 2 duration")
	A.eq(t2.info.EasingStyle, "Sine", "step 2 style")
	A.eq(t2.info.EasingDirection, "InOut", "step 2 direction")
	A.eq(t2.info.DelayTime, 0.04, "step 2 delay")
	A.eq(t1.goals.Size, UDim2.new(0.5, 0, 0.4, 0), "step 1 goal")
	A.eq(t2.goals.BackgroundTransparency, 0, "step 2 goal")
	-- `from` applied at play time, before the tweens run
	A.eq(frame.Size, UDim2.new(0, 0, 0, 0), "from applied to Size")
	A.eq(frame.BackgroundTransparency, 1, "from applied to transparency")
	A.eq(adapter.log.played, 2, "both played")
	A.eq(#h.tweens, 2, "handle exposes per-step tweens")
	A.eq(h.tweens[1].step, 1, "per-step entry 1")
	A.eq(h.tweens[2].step, 2, "per-step entry 2")
end

function T.plain_fields_without_tweeninfo_builder()
	local adapter = Fake.adapter()
	adapter.tweenInfo = nil
	local motion = Motion.new(tokens(), adapter, { datatypes = Fake.datatypes })
	motion:play("panel.open", Fake.instance("Panel", { Size = UDim2.new(), BackgroundTransparency = 0 }))
	local info = adapter.log.created[1].info
	A.eq(info._fake, nil, "plain fields table")
	A.eq(info.Time, 0.24, "Time")
	A.eq(info.EasingStyle, "Quad", "style name")
end

function T.stagger_order()
	local motion, adapter = setup()
	local list = Fake.instance("List")
	-- added in a scrambled order; one non-GuiObject child (a layout) is skipped
	Fake.child(list, Fake.instance("Layout", {}, { gui = false, className = "UIListLayout" }))
	Fake.child(list, Fake.instance("C", { LayoutOrder = 1, BackgroundTransparency = 0 }))
	Fake.child(list, Fake.instance("B", { LayoutOrder = 2, BackgroundTransparency = 0 }))
	Fake.child(list, Fake.instance("A", { LayoutOrder = 2, BackgroundTransparency = 0 }))
	Fake.child(list, Fake.instance("Z", { LayoutOrder = 0, BackgroundTransparency = 0 }))
	local twin1 = Fake.child(list, Fake.instance("Same", { LayoutOrder = 3, BackgroundTransparency = 0 }))
	local twin2 = Fake.child(list, Fake.instance("Same", { LayoutOrder = 3, BackgroundTransparency = 0 }))
	local h = motion:play("list.items_in", list)
	local names, delays = {}, {}
	for _, t in adapter.log.created do
		table.insert(names, t.instance.Name)
		table.insert(delays, t.info.DelayTime)
	end
	A.list(names, { "Z", "C", "A", "B", "Same", "Same" }, "LayoutOrder, then Name")
	A.eq(adapter.log.created[5].instance, twin1, "equal keys keep GetChildren order")
	A.eq(adapter.log.created[6].instance, twin2, "equal keys keep GetChildren order (2)")
	for k, d in delays do
		A.near(d, 0.05 + 0.03 * (k - 1), 1e-12, "stagger delay " .. k)
	end
	A.eq(h.tweens[3].child, 2, "child rank recorded")
	-- the same order every time
	local adapter2 = Fake.adapter()
	Motion.new(tokens(), adapter2, { datatypes = Fake.datatypes }):play("list.items_in", list)
	for i, t in adapter2.log.created do
		A.eq(t.instance, adapter.log.created[i].instance, "deterministic order " .. i)
	end
end

function T.by_values_resolved_at_play()
	local motion, adapter = setup()
	local button = Fake.instance("Button", { Size = UDim2.new(0, 100, 0, 50) })
	motion:play("button.press", button)
	local g1, g2 = adapter.log.created[1].goals.Size, adapter.log.created[2].goals.Size
	A.eq(g1, UDim2.new(0, 96, 0, 46), "first step: current value + by")
	A.eq(g2, UDim2.new(0, 100, 0, 50), "second step: previous target + by")
	A.eq(button.Size, UDim2.new(0, 100, 0, 50), "no 'from': the value is not touched at play")
	-- once that press has finished, a different current value gives different goals
	adapter.log.created[1]:complete()
	adapter.log.created[2]:complete()
	button.Size = UDim2.new(0.5, 10, 0.25, 20)
	motion:play("button.press", button)
	A.eq(adapter.log.created[3].goals.Size, UDim2.new(0.5, 6, 0.25, 16), "re-resolved at the second play")
	A.eq(adapter.log.created[4].goals.Size, UDim2.new(0.5, 10, 0.25, 20), "second step re-resolved")
	-- Color3 has no + operator in Roblox: components are added
	local swatch = Fake.instance("Swatch", { BackgroundColor3 = Color3.new(0.25, 0.5, 0.5) })
	motion:play("tint.flash", swatch)
	local c = adapter.log.created[5].goals.BackgroundColor3
	A.near(c.R, 0.75, 1e-6, "color by R")
	A.near(c.G, 0.5, 1e-6, "color by G")
end

function T.cancel_stops_all_steps()
	local motion, adapter = setup()
	local list = Fake.instance("List")
	for i = 1, 3 do
		Fake.child(list, Fake.instance("Item" .. i, { LayoutOrder = i, BackgroundTransparency = 0 }))
	end
	local h = motion:play("list.items_in", list)
	local states = {}
	h:finished(function(s)
		table.insert(states, s)
	end)
	adapter.log.created[1]:complete()
	h:cancel()
	A.eq(h.state, "cancelled", "state")
	for i, t in adapter.log.created do
		A.eq(t.cancelled, true, "tween " .. i .. " cancelled")
	end
	A.eq(adapter.log.cancelled, 3, "Cancel called once per tween")
	A.list(states, { "cancelled" }, "finished fires once with 'cancelled'")
	h:cancel() -- idempotent
	A.eq(adapter.log.cancelled, 3, "second cancel does nothing")
	-- late completion events after cancel are ignored
	adapter.log.created[2]:complete()
	A.list(states, { "cancelled" }, "no second finished")
end

function T.finished_after_all_steps_complete()
	local motion, adapter = setup()
	local h = motion:play("panel.open", Fake.instance("Panel", { Size = UDim2.new(), BackgroundTransparency = 0 }))
	local got = {}
	h:finished(function(s)
		table.insert(got, s)
	end)
	adapter.log.created[2]:complete()
	A.eq(#got, 0, "not finished after one of two")
	adapter.log.created[2]:complete() -- a duplicate event must not count twice
	A.eq(#got, 0, "duplicate completion ignored")
	adapter.log.created[1]:complete()
	A.list(got, { "completed" }, "finished once")
	local late = nil
	h:finished(function(s)
		late = s
	end)
	A.eq(late, "completed", "a late subscriber is called right away")
	local conn = motion:play("panel.open", Fake.instance("P2", { Size = UDim2.new(), BackgroundTransparency = 0 })):finished(function()
		error("disconnected callback must not run")
	end)
	conn.Disconnect()
	adapter.log.created[3]:complete()
	adapter.log.created[4]:complete()
end

function T.marks_trace()
	local motion, adapter = setup()
	local rec = Fake.recorder()
	local order = {}
	local panel = Fake.instance("Panel", { Size = UDim2.new(1, 0, 1, 0), BackgroundTransparency = 0 })
	-- the mark comes before anything is changed or created
	function rec:mark(label)
		table.insert(order, { "mark", label, panel.Size, #adapter.log.created })
		return true
	end
	motion:play("panel.open", panel, { trace = rec })
	A.eq(#order, 1, "one mark")
	A.eq(order[1][2], "motion:panel.open", "mark label")
	A.eq(order[1][3], UDim2.new(1, 0, 1, 0), "mark before 'from' is applied")
	A.eq(order[1][4], 0, "mark before any tween is created")
	-- non-ASCII motion names are marked as they are
	local t = tokens()
	t.motions["панель.открыть"] = t.motions["panel.open"]
	local rec2 = Fake.recorder()
	Motion.new(t, Fake.adapter(), { datatypes = Fake.datatypes }):play("панель.открыть", Fake.instance("P", { Size = UDim2.new(), BackgroundTransparency = 0 }), { trace = rec2 })
	A.list(rec2.marks, { "motion:панель.открыть" }, "unicode mark")
	-- no trace: no mark, no error
	motion:play("panel.open", panel)
end

function T.no_children_finishes_at_once()
	local motion, adapter = setup()
	local h = motion:play("empty.children", Fake.instance("Empty"))
	A.eq(#adapter.log.created, 0, "no tweens")
	A.eq(h.state, "completed", "finished right away")
end

function T.errors()
	local motion = setup()
	A.raises(function()
		motion:play("does.not.exist", Fake.instance("X"))
	end, "unknown motion", "unknown motion")
	A.raises(function()
		Motion.new({ schema = "something/v9", motions = {} }, Fake.adapter())
	end, "schema", "wrong token schema")
	A.raises(function()
		Motion.new(tokens(), { create = 5 })
	end, "adapter", "bad adapter")
	A.raises(function()
		motion:play("panel.open", nil)
	end, "guiObject", "nil object")
end

-- review fix 3: a step tween that ends Cancelled by anything but the handle
function T.external_cancel_interrupts()
	local motion, adapter = setup()
	local h = motion:play("button.press", Fake.instance("Btn", { Size = UDim2.new(0, 120, 0, 40) }))
	local got = {}
	h:finished(function(s)
		table.insert(got, s)
	end)
	adapter.log.created[1]:Cancel() -- e.g. the engine, another tween, the instance destroyed
	A.eq(h.state, "playing", "still waiting for the other step")
	adapter.log.created[2]:complete()
	A.eq(h.state, "interrupted", "ended, but not completed")
	A.list(got, { "interrupted" }, "finished fires once with 'interrupted'")
	-- every step cancelled externally
	local h2 = motion:play("panel.open", Fake.instance("P", { Size = UDim2.new(), BackgroundTransparency = 0 }))
	adapter.log.created[3]:Cancel()
	adapter.log.created[4]:Cancel()
	A.eq(h2.state, "interrupted", "all steps cancelled externally")
end

-- review fix 3/4: a replay supersedes the live handle
function T.replay_supersedes_live_handle()
	local motion, adapter = setup()
	local btn = Fake.instance("Btn", { Size = UDim2.new(0, 120, 0, 40) })
	local h1 = motion:play("button.press", btn)
	local got = {}
	h1:finished(function(s)
		table.insert(got, s)
	end)
	local h2 = motion:play("button.press", btn)
	A.eq(h1.state, "interrupted", "old handle superseded")
	A.list(got, { "interrupted" }, "old handle's finished fired")
	A.eq(adapter.log.created[1].cancelled and adapter.log.created[2].cancelled, true, "old tweens cancelled")
	A.eq(h2.state, "playing", "new handle plays")
	-- another motion on an unrelated property does not supersede
	local panel = Fake.instance("Panel", { Size = UDim2.new(), BackgroundTransparency = 0, BackgroundColor3 = Color3.new(0, 0, 0) })
	local ha = motion:play("panel.open", panel)
	motion:play("tint.flash", panel)
	A.eq(ha.state, "playing", "no overlap, no supersede")
	-- a different motion on an overlapping property does
	motion:play("button.press", panel)
	A.eq(ha.state, "interrupted", "overlapping Size superseded")
end

-- review fix 4: repeated presses mid-motion never drift
function T.repeated_presses_do_not_drift()
	local motion, adapter = setup()
	local btn = Fake.instance("Btn", { Size = UDim2.new(0, 120, 0, 40) })
	for i = 1, 5 do
		motion:play("button.press", btn)
		btn.Size = UDim2.new(0, 118 - i, 0, 38 - i) -- what the engine wrote half way
	end
	local n = #adapter.log.created
	A.eq(adapter.log.created[n - 1].goals.Size, UDim2.new(0, 116, 0, 36), "shrink from the rest size")
	A.eq(adapter.log.created[n].goals.Size, UDim2.new(0, 120, 0, 40), "restore to the rest size")
	-- after it completes, a new rest is read from the instance
	adapter.log.created[n - 1]:complete()
	adapter.log.created[n]:complete()
	btn.Size = UDim2.new(0, 200, 0, 50)
	motion:play("button.press", btn)
	A.eq(adapter.log.created[n + 2].goals.Size, UDim2.new(0, 200, 0, 50), "new rest after completion")
end

-- review fix 5: play() checks everything before any side effect
function T.play_is_atomic_on_error()
	local motion, adapter = setup()
	local rec = Fake.recorder()
	local list = Fake.instance("List")
	local a = Fake.child(list, Fake.instance("A", { LayoutOrder = 1, BackgroundTransparency = 0 }))
	Fake.child(list, Fake.instance("B", { LayoutOrder = 2 })) -- no BackgroundTransparency
	local ok, err = pcall(function()
		motion:play("list.items_in", list, { trace = rec })
	end)
	A.eq(ok, false, "play raised")
	A.truthy(string.find(tostring(err), "nothing was changed", 1, true), "error says nothing changed")
	A.truthy(string.find(tostring(err), "B has no BackgroundTransparency", 1, true), "error names the child and property")
	A.eq(a.BackgroundTransparency, 0, "child A's 'from' not written")
	A.eq(#rec.marks, 0, "no mark")
	A.eq(#adapter.log.created, 0, "no tween")
	-- a failing play does not cancel a live handle either
	local btn = Fake.instance("Btn", { Size = UDim2.new(0, 120, 0, 40) })
	local h = motion:play("button.press", btn)
	-- panel.open would supersede Size, but btn has no BackgroundTransparency
	A.raises(function()
		motion:play("panel.open", btn)
	end, "nothing was changed", "invalid replay")
	A.eq(h.state, "playing", "the live handle was not superseded")
	A.eq(btn.Size, UDim2.new(0, 120, 0, 40), "no 'from' written")
	-- wrong value type on the instance
	local wrong = Fake.instance("W", { Size = 5 })
	A.raises(function()
		motion:play("button.press", wrong)
	end, "has no Size property of type udim2", "type checked")
	A.eq(wrong.Size, 5, "untouched")
end

function T.spring_adapter_example_contract()
	-- the example adapter, driven by a fake spring library
	local SpringAdapter = require("../adapters/SpringAdapter.example")
	local calls = {}
	local settle = {}
	local lib = {
		target = function(inst, damping, freq, goals)
			table.insert(calls, { "target", inst.Name, damping, freq, goals })
		end,
		stop = function(inst, props)
			table.insert(calls, { "stop", inst.Name, #props })
		end,
		onSettled = function(inst, props, cb)
			table.insert(settle, cb)
			return function() end
		end,
	}
	local scheduled = {}
	local adapter = SpringAdapter.new(lib, function(s, fn)
		table.insert(scheduled, { s, fn })
	end)
	local motion = Motion.new(tokens(), adapter, { datatypes = Fake.datatypes })
	local h = motion:play("button.press", Fake.instance("Button", { Size = UDim2.new(0, 100, 0, 50) }))
	A.eq(#scheduled, 2, "both steps scheduled")
	A.eq(scheduled[2][1], 0.08, "delay honoured")
	for _, s in scheduled do
		s[2]()
	end
	A.eq(calls[1][1], "target", "spring targeted")
	A.near(calls[1][4], 1 / 0.08, 1e-9, "frequency from duration")
	A.eq(calls[2][3], 0.6, "Back gets less damping")
	local done = nil
	h:finished(function(s)
		done = s
	end)
	for _, cb in settle do
		cb()
	end
	A.eq(done, "completed", "settled springs complete the motion")
end

-- ---------------------------------------------------------------- chained steps
-- Studio 0.751 (session d784fb8e): a DELAYED tween cancels the running tween
-- on the same property when it is Played. With a scheduler in the adapter, a
-- later step on the same instance property is created at play() but Played
-- only once its time has come and the earlier step has ended.

local function scheduledSetup()
	local adapter = Fake.adapter()
	local timers = {}
	adapter.schedule = function(seconds, fn)
		local t = { seconds = seconds, fn = fn, cancelled = false }
		table.insert(timers, t)
		return function()
			t.cancelled = true
		end
	end
	local function fire(i)
		local t = timers[i]
		if not t.cancelled then
			t.fn()
		end
	end
	return Motion.new(tokens(), adapter, { datatypes = Fake.datatypes }), adapter, timers, fire
end

function T.chained_step_waits_for_its_time_and_the_previous_step()
	local motion, adapter, timers, fire = scheduledSetup()
	local h = motion:play("button.press", Fake.instance("Btn", { Size = UDim2.new(0, 100, 0, 50) }))
	local t1, t2 = adapter.log.created[1], adapter.log.created[2]
	A.eq(#adapter.log.created, 2, "both tweens created at play()")
	A.eq(adapter.log.played, 1, "only step 1 played at play()")
	A.eq(t1.playing, true, "step 1 playing")
	A.eq(t2.playing, false, "step 2 not played yet")
	A.eq(t1.info.DelayTime, 0, "step 1 delay")
	A.eq(t2.info.DelayTime, 0, "step 2's delay is waited by the scheduler")
	A.eq(#timers, 1, "one scheduled start")
	A.eq(timers[1].seconds, 0.08, "scheduled at the step's delay")
	A.eq(h.tweens[2].chained, true, "entry marked chained")
	A.eq(h.tweens[2].startAt, 0.08, "entry keeps its start time")
	A.eq(h.tweens[1].chained, nil, "first step not chained")
	A.eq(t2.goals.Size, UDim2.new(0, 100, 0, 50), "goal still resolved at play()")
	-- the time comes before step 1 has ended (same frame, timer first): wait
	fire(1)
	A.eq(t2.playing, false, "not before step 1 ends")
	t1:complete()
	A.eq(t2.playing, true, "step 2 played when step 1 completed")
	A.eq(adapter.log.played, 2)
	local got = nil
	h:finished(function(s)
		got = s
	end)
	A.eq(got, nil, "still playing")
	t2:complete()
	A.eq(got, "completed")
	-- the other order: step 1 ends first, step 2 waits for its time
	local h2 = motion:play("button.press", Fake.instance("Btn2", { Size = UDim2.new(0, 100, 0, 50) }))
	local u1, u2 = adapter.log.created[3], adapter.log.created[4]
	u1:complete()
	A.eq(u2.playing, false, "not before its time")
	fire(2)
	A.eq(u2.playing, true, "played when its time came")
	u2:complete()
	A.eq(h2.state, "completed")
end

function T.other_properties_and_children_keep_delaytime()
	local motion, adapter, timers = scheduledSetup()
	motion:play("panel.open", Fake.instance("Panel", { Size = UDim2.new(), BackgroundTransparency = 0 }))
	A.eq(#timers, 0, "no step shares a property: nothing scheduled")
	A.eq(adapter.log.played, 2, "both played at play()")
	A.eq(adapter.log.created[2].info.DelayTime, 0.04, "DelayTime kept")
	local list = Fake.instance("List")
	for i = 1, 3 do
		Fake.child(list, Fake.instance("Item" .. i, { LayoutOrder = i, BackgroundTransparency = 0 }))
	end
	motion:play("list.items_in", list)
	A.eq(#timers, 0, "one step per child property: nothing scheduled")
	for k = 3, 5 do
		A.near(adapter.log.created[k].info.DelayTime, 0.05 + 0.03 * (k - 3), 1e-12, "stagger delay kept " .. k)
	end
end

function T.cancel_and_supersede_drop_pending_chained_steps()
	local motion, adapter, timers, fire = scheduledSetup()
	local btn = Fake.instance("Btn", { Size = UDim2.new(0, 100, 0, 50) })
	local h = motion:play("button.press", btn)
	local states = {}
	h:finished(function(s)
		table.insert(states, s)
	end)
	local t1, t2 = adapter.log.created[1], adapter.log.created[2]
	h:cancel()
	A.list(states, { "cancelled" })
	A.eq(t1.cancelled, true, "the playing step is cancelled")
	A.eq(timers[1].cancelled, true, "the pending start is unscheduled")
	A.eq(t2.cancelled, false, "a never-played tween is not Cancel()ed")
	t1:complete() -- a late event
	fire(1) -- a scheduler that ignores the cancel
	A.eq(t2.playing, false, "the pending step never plays")
	A.eq(adapter.log.played, 1)
	-- supersede: the old handle's pending step must not play over the new one
	local h1 = motion:play("button.press", btn)
	local a1, a2 = adapter.log.created[3], adapter.log.created[4]
	local h2 = motion:play("button.press", btn)
	A.eq(h1.state, "interrupted", "superseded")
	A.eq(a1.cancelled, true)
	A.eq(timers[2].cancelled, true, "superseded handle's pending start unscheduled")
	timers[2].fn() -- even if it fires
	A.eq(a2.playing, false, "superseded pending step never plays")
	A.eq(h2.state, "playing")
	A.eq(adapter.log.created[5].playing, true, "the new handle's step 1 plays")
end

function T.chained_step_still_starts_after_an_external_interruption()
	local motion, adapter, timers, fire = scheduledSetup()
	local h = motion:play("button.press", Fake.instance("Btn", { Size = UDim2.new(0, 100, 0, 50) }))
	local t1, t2 = adapter.log.created[1], adapter.log.created[2]
	t1:Cancel() -- other code's tween on Size
	A.eq(h.state, "playing", "waits for step 2")
	A.eq(t2.playing, false, "not before its time")
	fire(1)
	A.eq(t2.playing, true, "step 2 starts on time")
	t2:complete()
	A.eq(h.state, "interrupted")
end

function T.default_adapter_schedules_with_task_delay()
	-- the TweenService adapter, with stand-ins for the Roblox globals it uses
	local fenv = getfenv(Motion.tweenServiceAdapter)
	local saved = { game = fenv.game, task = fenv.task }
	local delays = {}
	fenv.game = { GetService = function(_, n)
		assert(n == "TweenService")
		return {}
	end }
	fenv.task = { delay = function(s, fn)
		table.insert(delays, { s, fn })
	end }
	local ok, err = pcall(function()
		local a = Motion.tweenServiceAdapter()
		A.eq(type(a.schedule), "function", "schedule defined")
		local ran = 0
		local cancel = a.schedule(0.08, function()
			ran += 1
		end)
		A.eq(delays[1][1], 0.08, "task.delay with the step's delay")
		delays[1][2]()
		delays[1][2]()
		A.eq(ran, 1, "runs once")
		local cancel2 = a.schedule(0.1, function()
			ran += 1
		end)
		cancel2()
		delays[2][2]()
		A.eq(ran, 1, "a cancelled start does not run")
		cancel()
	end)
	fenv.game, fenv.task = saved.game, saved.task
	assert(ok, err)
end

return T
