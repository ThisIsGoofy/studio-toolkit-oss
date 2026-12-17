--!nonstrict
-- Offline tests of the TweenTrace core: change-only rows, frame rows and
-- gaps, overflow, gone instances, unknown properties, stats(), values.
local TweenTrace = require("../src/TweenTrace")
local Fake = require("./_fake")
local A = require("./_assert")
local roblox = require("@lune/roblox")

local T = {}

local function newRec(opts)
	opts = opts or {}
	local clock = Fake.clock(100.0, opts.autoStep)
	local adapter = Fake.adapter()
	local rec = TweenTrace.new({ maxRows = opts.maxRows or 1000, clock = clock.read, adapter = adapter, run = "t" })
	return rec, adapter, clock
end

local function frame(adapter, clock, dt)
	clock.advance(dt)
	adapter.step(dt)
end

T.change_only_rows = function()
	local rec, ad, clock = newRec()
	local box = Fake.instance("Box", { X = 1, Y = 5 })
	rec:track(box, { "X", "Y" })
	rec:start()
	frame(ad, clock, 1 / 60) -- first frame: both written
	frame(ad, clock, 1 / 60) -- unchanged
	frame(ad, clock, 1 / 60) -- unchanged
	box.props.X = 2
	frame(ad, clock, 1 / 60) -- X changed only
	box.props.X = 2
	frame(ad, clock, 1 / 60) -- set to same value: no row
	rec:stop()
	local rows = rec:dump().rows
	A.eq(Fake.count(rows, "F"), 5, "frame rows")
	local cs = Fake.ofKind(rows, "C")
	A.eq(#cs, 3, "change rows")
	A.eq(cs[3][2], 4, "changed on frame 4")
	A.eq(cs[3][5], 1, "prop index of X")
	A.eq(cs[3][6], 2, "new value")
end

T.change_only_compound_values = function()
	local rec, ad, clock = newRec()
	local box = Fake.instance("Box", { Position = roblox.UDim2.new(0, 10, 0.5, 20) })
	rec:track(box, { "Position" })
	rec:start()
	frame(ad, clock, 1 / 60)
	box.props.Position = roblox.UDim2.new(0, 10, 0.5, 20) -- equal, new object
	frame(ad, clock, 1 / 60)
	box.props.Position = roblox.UDim2.new(0, 10, 0.5, 21)
	frame(ad, clock, 1 / 60)
	local cs = Fake.ofKind(rec:dump().rows, "C")
	A.eq(#cs, 2, "UDim2 change rows")
	local v = cs[2][6]
	A.eq(#v, 4, "UDim2 encodes 4 numbers")
	A.eq(v[1], 0); A.eq(v[2], 10); A.eq(v[3], 0.5); A.eq(v[4], 21)
end

-- Review fix 5: a value that stays NaN is unchanged, not a new row every frame.
T.nan_is_unchanged = function()
	local rec, ad, clock = newRec()
	local box = Fake.instance("Box", { T = 0 / 0, P = roblox.UDim2.new(0 / 0, 5, 0, 5), C = roblox.Color3.new(0 / 0, 0, 0) })
	rec:track(box, { "T", "P", "C" })
	rec:start()
	for _ = 1, 5 do
		frame(ad, clock, 1 / 60)
	end
	A.eq(Fake.count(rec:dump().rows, "C"), 3, "only the first frame writes rows")
	box.props.T = 1
	frame(ad, clock, 1 / 60)
	box.props.T = 0 / 0
	frame(ad, clock, 1 / 60)
	frame(ad, clock, 1 / 60)
	A.eq(Fake.count(rec:dump().rows, "C"), 5, "NaN -> number -> NaN are real changes")
	rec:stop()
end

T.value_encodings = function()
	local k, v = TweenTrace.encodeValue(roblox.Color3.new(1, 0.5, 0))
	A.eq(k, "color3"); A.eq(#v, 3); A.eq(v[2], 0.5)
	k, v = TweenTrace.encodeValue(roblox.Vector2.new(3, 4))
	A.eq(k, "vector2"); A.eq(v[1], 3); A.eq(v[2], 4)
	k, v = TweenTrace.encodeValue(true)
	A.eq(k, "boolean"); A.eq(v, true)
	k, v = TweenTrace.encodeValue(45.5)
	A.eq(k, "number"); A.eq(v, 45.5)
	k = TweenTrace.encodeValue("text")
	A.eq(k, nil, "strings unsupported")
end

T.frame_rows_show_gaps = function()
	local rec, ad, clock = newRec()
	rec:start()
	for _ = 1, 3 do
		frame(ad, clock, 1 / 60)
	end
	frame(ad, clock, 0.2) -- a long frame
	frame(ad, clock, 1 / 60)
	rec:stop()
	local fs = Fake.ofKind(rec:dump().rows, "F")
	A.eq(#fs, 5)
	for i, r in fs do
		A.eq(r[2], i, "frame index")
	end
	A.near(fs[4][3] - fs[3][3], 0.2, 1e-9, "clock gap visible")
	A.near(fs[4][4], 0.2, 1e-12, "engine dt recorded")
	A.near(fs[2][3] - fs[1][3], 1 / 60, 1e-9)
end

T.overflow_stops_exactly_at_max_rows = function()
	local rec, ad, clock = newRec({ maxRows = 500 })
	local insts = {}
	for i = 1, 10 do
		local props = { P1 = 0, P2 = 0, P3 = 0, P4 = 0, P5 = 0 }
		insts[i] = Fake.instance("I" .. i, props)
		rec:track(insts[i], { "P1", "P2", "P3", "P4", "P5" })
	end
	rec:start()
	local n = 0
	for _ = 1, 30 do
		n += 1
		for _, inst in insts do
			for k in inst.props do
				inst.props[k] = n
			end
		end
		frame(ad, clock, 1 / 60)
	end
	local d = rec:dump()
	A.eq(#d.rows, 500, "rows exactly at cap")
	A.eq(d.overflow, true, "overflow flagged")
	A.truthy(type(d.overflow_t) == "number", "overflow time recorded")
	A.eq(d.overflow_frame, 10, "overflow on frame 10 (51 rows per frame)")
	A.eq(rec.running, false, "stopped")
	A.eq(ad.cb, nil, "unbound from the render step")
	A.eq(ad.unbinds, 1)
	A.eq(d.stats.overflow, true)
	-- no more rows after overflow, and marks are refused and counted
	A.eq(rec:mark("after"), false)
	A.eq(#rec:dump().rows, 500)
	A.eq(rec:dump().marks_rejected, 1)
end

T.overflow_edge_max_rows_1 = function()
	local rec, ad, clock = newRec({ maxRows = 1 })
	rec:track(Fake.instance("B", { X = 1 }), { "X" })
	rec:start()
	frame(ad, clock, 1 / 60)
	local d = rec:dump()
	A.eq(#d.rows, 1)
	A.eq(d.rows[1][1], "F")
	A.eq(d.overflow, true)
end

T.no_overflow_below_cap = function()
	local rec, ad, clock = newRec({ maxRows = 10 })
	rec:start()
	for _ = 1, 10 do
		frame(ad, clock, 1 / 60)
	end
	local d = rec:dump()
	A.eq(#d.rows, 10)
	A.eq(d.overflow, false, "exactly maxRows rows written is not an overflow")
	frame(ad, clock, 1 / 60)
	A.eq(rec:dump().overflow, true, "the next row trips it")
end

T.gone_destroyed_instance = function()
	local rec, ad, clock = newRec()
	local gui = Fake.instance("Gui", {})
	local a = Fake.instance("A", { X = 0 }, gui)
	local b = Fake.instance("B", { X = 0 }, gui)
	local ida = rec:track(a, { "X" })
	rec:track(b, { "X" })
	rec:start()
	frame(ad, clock, 1 / 60)
	Fake.destroy(a)
	a.props.X = 9
	b.props.X = 1
	frame(ad, clock, 1 / 60)
	a.props.X = 10
	b.props.X = 2
	frame(ad, clock, 1 / 60)
	local rows = rec:dump().rows
	local gs = Fake.ofKind(rows, "G")
	A.eq(#gs, 1, "one gone row")
	A.eq(gs[1][4], ida)
	A.eq(gs[1][5], "destroyed")
	A.eq(gs[1][2], 2, "gone on frame 2")
	local aRows, bRows = 0, 0
	for _, r in Fake.ofKind(rows, "C") do
		if r[4] == ida then aRows += 1 else bRows += 1 end
	end
	A.eq(aRows, 1, "no rows for A after it is gone")
	A.eq(bRows, 3, "B keeps recording")
end

T.gone_reparented_and_read_error = function()
	local rec, ad, clock = newRec()
	local gui = Fake.instance("Gui", {})
	local other = Fake.instance("Other", {})
	local a = Fake.instance("A", { X = 0 }, gui)
	local b = Fake.instance("B", { X = 0 }, gui)
	rec:track(a, { "X" })
	rec:track(b, { "X" })
	rec:start()
	frame(ad, clock, 1 / 60)
	a.Parent = other
	b.failRead = true -- property read starts failing: must not crash the sampler
	frame(ad, clock, 1 / 60)
	frame(ad, clock, 1 / 60)
	local gs = Fake.ofKind(rec:dump().rows, "G")
	A.eq(#gs, 2)
	A.eq(gs[1][5], "reparented")
	A.truthy(string.find(gs[2][5], "read_error", 1, true), "read error reason")
	A.eq(Fake.count(rec:dump().rows, "F"), 3, "recording continued")
end

T.unknown_property_errors_at_track_time = function()
	local rec, ad, clock = newRec()
	local box = Fake.instance("Box", { X = 0, Name = "text" })
	A.raises(function()
		rec:track(box, { "X", "NoSuchProperty" })
	end, "NoSuchProperty")
	A.raises(function()
		rec:track(box, { "Name" })
	end, "unsupported")
	A.raises(function()
		rec:track(box, { "X", "X" })
	end, "twice")
	A.eq(#rec.tracks, 0, "nothing half-tracked")
	rec:track(box, { "X" })
	rec:start()
	A.raises(function()
		rec:track(Fake.instance("Late", { X = 0 }), { "X" })
	end, "before start")
	frame(ad, clock, 1 / 60)
	A.eq(Fake.count(rec:dump().rows, "C"), 1)
end

T.effective_visibility_derived = function()
	local rec, ad, clock = newRec()
	local gui = Fake.instance("Gui", { Enabled = true, __class = "ScreenGui" })
	local holder = Fake.instance("Holder", { Visible = true }, gui)
	local box = Fake.instance("Box", { Visible = true }, holder)
	rec:track(box, { "Visible", "EffectiveVisible" })
	rec:start()
	frame(ad, clock, 1 / 60) -- true, true
	holder.props.Visible = false
	frame(ad, clock, 1 / 60) -- EffectiveVisible false
	holder.props.Visible = true
	gui.props.Enabled = false
	frame(ad, clock, 1 / 60) -- still false: no row
	gui.props.Enabled = true
	frame(ad, clock, 1 / 60) -- true again
	local cs = Fake.ofKind(rec:dump().rows, "C")
	local ev = {}
	for _, r in cs do
		if r[5] == 2 then table.insert(ev, r) end
	end
	A.eq(#ev, 3, "EffectiveVisible rows")
	A.eq(ev[1][6], true); A.eq(ev[2][6], false); A.eq(ev[2][2], 2); A.eq(ev[3][6], true); A.eq(ev[3][2], 4)
end

T.marks = function()
	local rec, ad, clock = newRec()
	A.eq(rec:mark("before start"), false)
	rec:start()
	frame(ad, clock, 1 / 60)
	A.eq(rec:mark("play:t1"), true)
	A.raises(function()
		rec:mark(string.char(0xff, 0xfe))
	end, "UTF-8")
	rec:stop()
	local ms = Fake.ofKind(rec:dump().rows, "M")
	A.eq(#ms, 1); A.eq(ms[1][4], "play:t1"); A.eq(ms[1][2], 1)
	A.eq(rec:dump().marks_rejected, 1)
end

T.stats_fields_present = function()
	local rec, ad, clock = newRec({ autoStep = 0.0001 })
	rec:track(Fake.instance("B", { X = 0 }), { "X" })
	local s0 = rec:stats()
	A.eq(s0.rows, 0)
	A.eq(s0.callback_seconds.n, 0)
	A.eq(s0.callback_seconds.mean, nil, "no invented numbers before any frame")
	rec:start()
	for i = 1, 20 do
		frame(ad, clock, 1 / 60)
	end
	local s = rec:stats()
	for _, k in { "rows", "max_rows", "frames", "frame_rows", "bytes_estimated", "overflow" } do
		A.truthy(s[k] ~= nil, "stats." .. k)
	end
	A.eq(s.rows, 21)
	A.eq(s.frames, 20)
	A.truthy(s.bytes_estimated > 0, "bytes estimated")
	local cb = s.callback_seconds
	A.eq(cb.n, 20)
	for _, k in { "mean", "p95", "max" } do
		A.truthy(type(cb[k]) == "number" and cb[k] > 0, "callback " .. k)
	end
	A.truthy(cb.max >= cb.p95 and cb.p95 >= 0, "max >= p95")
	A.truthy(rec:dump().stats ~= nil, "dump carries stats")
end

T.single_use = function()
	local rec = newRec()
	rec:start()
	A.raises(function()
		rec:start()
	end, "single-use")
end

-- ---------------------------------------------------------------- sampling modes (tt-timing)

T.engine_clock_adds_a_sixth_frame_column = function()
	local clock = Fake.clock(100.0)
	local ad = Fake.adapter()
	local gt = 7.0
	local rec = TweenTrace.new({ clock = clock.read, adapter = ad, run = "t", engineClock = function()
		return gt
	end })
	rec:track(Fake.instance("Box", { X = 1 }), { "X" })
	rec:start()
	frame(ad, clock, 1 / 60)
	gt += 1 / 60
	frame(ad, clock, 1 / 60)
	rec:stop()
	local fr = Fake.ofKind(rec.rows, "F")
	A.eq(#fr[1], 6, "6 columns")
	A.eq(fr[1][6], 7.0)
	A.near(fr[2][6], 7.0 + 1 / 60, 1e-12)
	local d = rec:dump()
	A.eq(d.sampling.clocks[2], "engine:time()")
	A.eq(d.sampling.mode, "render_last")
	-- without an engine clock the v0 five-column rows are unchanged
	local rec2, ad2, clock2 = newRec()
	rec2:track(Fake.instance("Box", { X = 1 }), { "X" })
	rec2:start()
	frame(ad2, clock2, 1 / 60)
	A.eq(#Fake.ofKind(rec2.rows, "F")[1], 5)
	A.eq(#rec2:dump().sampling.clocks, 1)
end

T.probes_read_the_target_at_other_events = function()
	local clock = Fake.clock(100.0)
	local ad = Fake.adapter()
	local handlers, unbound = {}, {}
	ad.bindEvent = function(name, fn, inst, prop)
		if name == "Missing" then
			return nil
		end
		handlers[name] = fn
		A.eq(prop, "X", "probe target property")
		return function()
			unbound[name] = true
			handlers[name] = nil
		end
	end
	local box = Fake.instance("Box", { X = 1 })
	local rec = TweenTrace.new({ clock = clock.read, adapter = ad, run = "t", probes = { "PostSimulation", "Missing" }, samplingMode = "render_last+probes" })
	rec:track(box, { "X" })
	rec:start()
	frame(ad, clock, 1 / 60)
	box.props.X = 2 -- the "engine" writes after the main sample
	clock.advance(0.004)
	handlers.PostSimulation()
	rec:stop()
	A.truthy(unbound.PostSimulation, "probe unbound on stop")
	local p = Fake.ofKind(rec.rows, "P")
	A.eq(#p, 1)
	A.eq(p[1][2], 1, "frame of the probe")
	A.eq(p[1][4], 1, "probe index")
	A.eq(p[1][5], "none", "no engine clock")
	A.eq(p[1][6], 2, "value at the probe")
	local d = rec:dump()
	A.eq(d.sampling.probes[1].bound, true)
	A.eq(d.sampling.probes[2].bound, false, "unavailable event recorded as unbound")
	A.eq(d.sampling.probe_target.track, 1)
	A.eq(d.sampling.mode, "render_last+probes")
end

T.probes_without_bind_event_are_unbound = function()
	local rec, ad, clock = newRec()
	rec.probeNames = { "PreSimulation" }
	rec:track(Fake.instance("Box", { X = 1 }), { "X" })
	rec:start()
	frame(ad, clock, 1 / 60)
	rec:stop()
	A.eq(Fake.count(rec.rows, "P"), 0)
	A.eq(rec:dump().sampling.probes[1].bound, false)
end

return T
