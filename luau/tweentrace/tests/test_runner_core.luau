--!nonstrict
-- Review fixes 1 and 7 (runner side): engine-expected values for EVERY
-- rendered frame in a tween's window; a minimal frame timer that never uses
-- the recorder; the recorder-off dump.
local RunnerCore = require("../kit/RunnerCore")
local TweenTrace = require("../src/TweenTrace")
local A = require("./_assert")
local serde = require("@lune/serde")

local T = {}

local function linear(alpha, style, direction)
	return alpha
end

local function framesDump(n, dt, overflowFrame)
	local rows = {}
	for f = 1, n do
		table.insert(rows, { "F", f, 10 + f * dt, dt, 0 })
		if f == 3 then
			table.insert(rows, { "C", f, 10 + f * dt, 1, 1, { 0, 1, 0, 1 } }) -- change rows are irrelevant
		end
	end
	return { rows = rows, overflow_frame = overflowFrame }
end

local function seg(id, playT, extra)
	local s = { id = id, object = "Box", property = "Position", play_t = playT, from = { 0, 0, 0, 0 }, to = { 0, 100, 0, 0 }, duration = 0.5, style = "Linear", direction = "In", delay = 0, expect = true }
	for k, v in extra or {} do
		s[k] = v
	end
	return s
end

local TRACK = { [1] = { object = "Box", props = { "Position" } } }

T.every_frame_in_window = function()
	local dt = 0.02
	local d = framesDump(60, dt)
	local playT = 10 + 10 * dt + 0.001
	local out = RunnerCore.expectedFrames(d, TRACK, { seg("t1", playT) }, linear)
	A.eq(#out, 50, "frames 11..60: every frame after play, not only change rows")
	A.eq(out[1][2], 11)
	A.near(out[1][4], (10 + 11 * dt - playT) / 0.5, 1e-12, "alpha at frame time")
	A.eq(out[#out][4], 1, "clamped after the end")
	A.eq(out[#out][5], 1, "eased from getValue")
end

T.cancel_freezes_alpha_and_superseded_window_ends = function()
	local dt = 0.02
	local d = framesDump(60, dt)
	local p1 = 10 + 5 * dt + 0.001
	local cancelT = p1 + 0.2
	local out = RunnerCore.expectedFrames(d, TRACK, { seg("t1", p1, { cancel_t = cancelT }) }, linear)
	A.near(out[#out][4], 0.4, 1e-9, "alpha frozen at cancel")
	local p2 = 10 + 20 * dt + 0.001
	local both = RunnerCore.expectedFrames(d, TRACK, { seg("t1", p1, { superseded_t = p2 }), seg("t2", p2) }, linear)
	local n1, n2 = 0, 0
	for _, e in both do
		if e[1] == "t1" then
			n1 += 1
			A.truthy(e[3] <= p2, "t1 window ends at t2's play")
		else
			n2 += 1
			A.truthy(e[3] > p2)
		end
	end
	A.eq(n1, 15); A.eq(n2, 40)
end

T.skips_untracked_unexpected_and_overflow = function()
	local dt = 0.02
	local d = framesDump(60, dt, 30)
	local playT = 10 + 10 * dt + 0.001
	local out = RunnerCore.expectedFrames(d, TRACK, { seg("t1", playT) }, linear)
	A.eq(out[#out][2], 29, "frames from overflow_frame on are excluded")
	A.eq(#RunnerCore.expectedFrames(d, TRACK, { seg("t1", playT, { expect = false }) }, linear), 0)
	A.eq(#RunnerCore.expectedFrames(d, TRACK, { seg("t1", playT, { property = "Size" }) }, linear), 0)
end

T.frame_timer_is_independent_of_the_recorder = function()
	local cb, unbinds = nil, 0
	local now = 5.0
	local timer = RunnerCore.newFrameTimer(function(fn)
		cb = fn
		return function()
			cb = nil
			unbinds += 1
		end
	end, function()
		return now
	end)
	for i = 1, 4 do
		now += 0.016
		cb(0.016)
	end
	local r = timer.stop()
	A.eq(r.n, 4); A.eq(#r.t, 4); A.near(r.t[4], 5.064, 1e-12); A.eq(r.dt[1], 0.016)
	A.eq(cb, nil, "unbound"); A.eq(unbinds, 1)
	timer.stop()
	A.eq(unbinds, 1, "stop is idempotent")
end

T.recorder_off_dump = function()
	local d = RunnerCore.offDump("run_off", { device_class = "desktop-studio", scenario = "overhead.baseline" })
	A.eq(#d.rows, 0, "no recorder rows")
	A.eq(d.recorder, "off")
	d.frame_timer = { t = { 1, 2 }, dt = { 0.5, 0.5 }, n = 2, source = "runner minimal frame timer" }
	local back = serde.decode("json", TweenTrace.decode(TweenTrace.encode(d))["run_off"])
	A.eq(back.recorder, "off"); A.eq(back.frame_timer.n, 2)
end

-- Review fix 2 support: the engine's offset rounding rule is probed, not
-- guessed. Each rule is told apart from the others by the probe offsets.
T.classify_rounding_rules = function()
	for _, name in RunnerCore.ROUNDER_ORDER do
		local fn = RunnerCore.ROUNDERS[name]
		local r = RunnerCore.probeRounding(function(x)
			_G.__probe = fn(x)
		end, function()
			return _G.__probe
		end)
		A.eq(r.mode, name, "probe identifies " .. name)
	end
	A.eq(RunnerCore.classifyRounding({ { 0.5, 0.5 }, { 1.5, 1.5 } }), "none")
	A.eq(RunnerCore.classifyRounding({ { 0.5, 7 } }), "unknown")
end

T.lune_udim2_rounding_is_probed = function()
	local roblox = require("@lune/roblox")
	local v = nil
	local r = RunnerCore.probeRounding(function(x)
		v = roblox.UDim2.new(0, x, 0, 0)
	end, function()
		return v.X.Offset
	end)
	-- Lune's UDim2 stores integer offsets; whatever its rule, the probe names
	-- exactly one (an offline fact about Lune, not about Roblox)
	A.truthy(r.mode ~= "unknown" and r.mode ~= "none", "Lune rule identified: " .. r.mode)
	print("  Lune UDim2 offset rounding:", r.mode)
end

-- Automatic session: control lines and per-scenario cleanup.
T.control_lines = function()
	A.eq(RunnerCore.startLine("s1", 41, "desktop-studio", "all"), "TTRACE-START|s1|41|desktop-studio|all")
	A.eq(RunnerCore.progressLine("s1", 3, 41, "easing.quad_in", true, "s1-003", 12), "TTRACE-PROGRESS|s1|3/41|easing.quad_in|ok|s1-003|12")
	A.eq(RunnerCore.progressLine("s1", 4, 41, "x.y", false, "s1-004", 12), "TTRACE-PROGRESS|s1|4/41|x.y|failed|s1-004|0")
	A.eq(RunnerCore.doneLine("s1", 41, 900), "TTRACE-DONE|s1|41|900")
	-- spaces and pipes can never leak into a control line
	A.eq(RunnerCore.startLine("s 1", 1, "desktop-studio", "durations, easing|x"), "TTRACE-START|s_1|1|desktop-studio|durations,_easing_x")
	for _, l in { RunnerCore.doneLine("s1", 1, 1), RunnerCore.startLine("s1", 1, "emulator", "representative") } do
		A.truthy(not string.find(l, "TTRACE|", 1, true), "control lines never look like chunks")
	end
	A.eq(RunnerCore.defaultGroups("desktop-studio"), "all")
	A.eq(RunnerCore.defaultGroups("emulator"), "representative")
	A.eq(RunnerCore.defaultGroups("physical"), "representative")
end

T.cleanup_runs_every_step_even_when_one_fails = function()
	local log = {}
	local ctx = {
		rec = { stop = function()
			table.insert(log, "rec")
			error("boom")
		end },
		timer = { stop = function()
			table.insert(log, "timer")
		end },
		tweens = {
			a = { Cancel = function()
				table.insert(log, "tween")
			end },
			b = { Cancel = function()
				error("gone")
			end },
		},
		gui = { Destroy = function()
			table.insert(log, "gui")
		end },
	}
	local failures = RunnerCore.cleanup(ctx)
	A.eq(failures, 2, "two steps raised, both were contained")
	local seen = table.concat(log, ",")
	for _, step in { "rec", "timer", "tween", "gui" } do
		A.truthy(string.find(seen, step, 1, true), "ran " .. step)
	end
	A.eq(RunnerCore.cleanup({}), 0, "empty context is fine")
end

-- With a real recorder: cleanup unbinds the sampler.
T.cleanup_unbinds_real_recorder = function()
	local Fake = require("./_fake")
	local ad = Fake.adapter()
	local rec = TweenTrace.new({ adapter = ad, clock = Fake.clock().read, run = "c" })
	rec:start()
	A.truthy(ad.cb ~= nil, "bound")
	RunnerCore.cleanup({ rec = rec })
	A.eq(ad.cb, nil, "unbound after cleanup")
	A.eq(rec.running, false)
end

-- ---------------------------------------------------------------- frame-step time base (tt-timing)

local function rowsAt(ts)
	local rows = {}
	for i, t in ts do
		table.insert(rows, { "F", i, t, if i > 1 then t - ts[i - 1] else 0.016, 0 })
	end
	return rows
end

T.frame_step_times_rule = function()
	local ts = {}
	for i = 1, 30 do
		ts[i] = 10 + i * 0.0165 + (if i % 3 == 0 then 0.002 else 0)
	end
	local rows = rowsAt(ts)
	local s = seg("t1", ts[5] + 0.004)
	local out = RunnerCore.frameStepTimes(rows, s, math.huge)
	A.eq(out[1][1], 6, "first window frame")
	A.eq(out[1][3], 0, "elapsed 0 at the first frame after Play()")
	A.near(out[2][3], ts[6] - ts[5], 1e-12, "previous frame's time minus the anchor")
	A.near(out[10][3], ts[14] - ts[5], 1e-12)
	A.eq(#RunnerCore.frameStepTimes(rows, seg("t1", ts[1] - 1), math.huge), 0, "no anchor")
end

T.frame_step_delay_and_cancel = function()
	local ts = {}
	for i = 1, 60 do
		ts[i] = 10 + i * 0.0167
	end
	local rows = rowsAt(ts)
	local out = RunnerCore.frameStepTimes(rows, seg("t1", ts[3] + 0.003, { delay = 0.1 }), math.huge)
	local j = nil
	for k, e in out do
		if j == nil and e[3] == 0 and k > 1 and ts[e[1] - 1] - ts[3] >= 0.1 then
			j = k
		end
	end
	A.truthy(j, "delay end found")
	A.near(out[j + 1][3], ts[out[j + 1][1] - 1] - ts[out[j][1] - 1], 1e-12, "movement restarts at the delay step")
	local c = RunnerCore.frameStepTimes(rows, seg("t1", ts[3] + 0.004, { duration = 1.0, cancel_t = ts[13] + 0.004 }), math.huge)
	-- window starts at frame 4; frame 15 still shows the step of the cancel frame
	A.near(c[12][3], ts[13] - ts[3], 1e-12)
	A.eq(c[13][3], c[12][3], "frozen after cancel")
	A.eq(c[#c][3], c[12][3])
end

T.expected_frames_frame_step_rows = function()
	local ts = {}
	for i = 1, 40 do
		ts[i] = 10 + i * 0.02
	end
	local d = { rows = rowsAt(ts) }
	local out = RunnerCore.expectedFramesFrameStep(d, TRACK, { seg("t1", ts[10] + 0.001) }, function(a)
		return a * a
	end)
	A.eq(out[1][1], "t1")
	A.eq(out[1][2], 11)
	A.near(out[2][4], (ts[11] - ts[10]) / 0.5, 1e-12, "alpha")
	A.near(out[2][5], out[2][4] * out[2][4], 1e-15, "eased from getValue")
	A.near(out[2][6], ts[11] - ts[10], 1e-12, "elapsed column")
end

-- A fake engine that steps a tween AFTER the main sample of each frame at the
-- frame's own time, with Play() backdated to its frame: the frame_step table
-- reproduces every recorded value; the play_clock table does not.
T.fake_engine_matches_frame_step_only = function()
	local Fake = require("./_fake")
	local clock = Fake.clock(50.0)
	local ad = Fake.adapter()
	local box = Fake.instance("Box", { Position = 100 })
	local rec = TweenTrace.new({ clock = clock.read, adapter = ad, run = "e", maxRows = 5000 })
	rec:track(box, { "Position" }, "Box")
	rec:start()
	local dts = { 0.016, 0.019, 0.013, 0.022, 0.0165, 0.012 }
	local playT, startT, frameT = nil, nil, nil
	local s = nil
	for f = 1, 60 do
		local dt = dts[f % #dts + 1]
		clock.advance(dt)
		frameT = clock.now
		ad.step(dt) -- main sample of frame f
		if startT then -- engine tween step after the sample, at the frame's time
			local a = math.clamp((frameT - startT) / 0.5, 0, 1)
			box.props.Position = math.floor(100 + 400 * a + 0.5) -- the X offset only
		end
		if f == 10 then -- Heartbeat: Play()
			clock.advance(0.004)
			playT = clock.now
			startT = frameT
			s = seg("t1", playT, { from = { 0, 100, 0, 200 }, to = { 0, 500, 0, 200 } })
		end
	end
	rec:stop()
	local d = rec:dump()
	local recorded = {}
	local cur = nil
	local byFrame = {}
	for _, r in d.rows do
		if r[1] == "C" then
			byFrame[r[2]] = r[6]
		end
	end
	for _, r in d.rows do
		if r[1] == "F" then
			if byFrame[r[2]] then
				cur = byFrame[r[2]]
			end
			recorded[r[2]] = cur
		end
	end
	local id = function(a)
		return a
	end
	local fs = RunnerCore.expectedFramesFrameStep(d, TRACK, { s }, id)
	local pc = RunnerCore.expectedFrames(d, TRACK, { s }, id)
	local maxFs, maxPc = 0, 0
	for _, e in fs do
		maxFs = math.max(maxFs, math.abs(recorded[e[2]] - (100 + 400 * e[5])))
	end
	for _, e in pc do
		maxPc = math.max(maxPc, math.abs(recorded[e[2]] - (100 + 400 * e[5])))
	end
	A.truthy(maxFs <= 0.5 + 1e-9, "frame_step within the rounding step, got " .. maxFs)
	A.truthy(maxPc > 3, "play_clock off by a speed x lag, got " .. maxPc)
end

-- v2 tween rounding probe (stream tt-probe). An engine model: 60 fps frames,
-- Play() 4 ms after a render step, the value of frame k = rule(target *
-- (S_(k-1) - S_p)), as measured on desktop Studio.
local function probeSamples(rule, opts)
	opts = opts or {}
	local P = RunnerCore.TWEEN_PROBE
	local dt, t0 = 1 / 60, 100
	local samples = {}
	local playT = t0 + 5 * dt + 0.004
	local anchor = t0 + 5 * dt
	local prev = nil
	for k = 0, 75 do
		local t = t0 + k * dt
		local s = { t }
		for i, target in P.targets do
			local v = 0
			if t > playT and prev ~= nil and not opts.frozen then
				local e = (prev - anchor) + (opts.shift or 0)
				v = rule(target * math.clamp(e / P.duration, 0, 1))
			end
			s[i + 1] = v
		end
		table.insert(samples, s)
		prev = t
	end
	return samples, playT
end

local function classify(rule, opts)
	local samples, playT = probeSamples(rule, opts)
	local readings, anchored = RunnerCore.tweenProbeReadings(samples, playT)
	A.truthy(anchored, "anchored")
	return RunnerCore.classifyTweenProbe({ targets = RunnerCore.TWEEN_PROBE.targets, duration = RunnerCore.TWEEN_PROBE.duration, readings = readings })
end

T.tween_probe_readings_use_the_frame_step_base = function()
	local samples = { { 1.0, 0, 0 }, { 1.016, 0, 0 }, { 1.033, 1, -1 }, { 1.05, 2, -2 } }
	local r, anchored = RunnerCore.tweenProbeReadings(samples, 1.02)
	A.truthy(anchored, "anchored")
	A.eq(#r, 2)
	A.near(r[1][1], 0, 1e-12, "first frame after Play shows elapsed 0")
	A.near(r[2][1], 0.017, 1e-12, "then the previous frame's time")
	A.eq(r[2][2], 2)
	local none, ok = RunnerCore.tweenProbeReadings({ { 2.0, 0, 0 } }, 1.0)
	A.eq(ok, false)
	A.eq(#none, 0)
end

T.tween_probe_classifies_each_rule = function()
	for name, rule in { round = RunnerCore.ROUNDERS.round, floor = RunnerCore.ROUNDERS.floor, ceil = RunnerCore.ROUNDERS.ceil, trunc = RunnerCore.ROUNDERS.trunc } do
		local c = classify(rule)
		A.eq(c.mode, name, "rule " .. name .. " (" .. tostring(c.reason) .. ")")
		A.truthy(c.counted >= RunnerCore.TWEEN_PROBE.minReadings, "counted " .. c.counted)
		for _, other in RunnerCore.TWEEN_ROUNDERS do
			if other ~= name then
				A.truthy(c.refuting[other] >= RunnerCore.TWEEN_PROBE.minRefuting, other .. " refuted")
			end
		end
	end
end

T.tween_probe_survives_a_one_frame_time_error = function()
	A.eq(classify(RunnerCore.ROUNDERS.round, { shift = 1 / 60 }).mode, "round")
	A.eq(classify(RunnerCore.ROUNDERS.round, { shift = -1 / 60 }).mode, "round")
end

T.tween_probe_never_moved_is_not_a_rule = function()
	-- the second real run (6b2301951212): every v1 read was 0
	local c = classify(RunnerCore.ROUNDERS.round, { frozen = true })
	A.eq(c.mode, "not_moving")
	A.eq(c.moved, 0)
end

T.tween_probe_refuses_mixed_or_thin_evidence = function()
	local P = RunnerCore.TWEEN_PROBE
	local n = 0
	local mixed = classify(function(x)
		n += 1
		return if n % 2 == 0 then RunnerCore.ROUNDERS.round(x) else RunnerCore.ROUNDERS.floor(x)
	end)
	A.eq(mixed.mode, "unknown")
	A.eq(mixed.reason, "no_rule_fits_every_reading")
	local thin = RunnerCore.classifyTweenProbe({ targets = P.targets, duration = P.duration, readings = { { 0.25, 1, -1 }, { 0.5, 2, -2 } } })
	A.eq(thin.mode, "unknown")
	A.eq(thin.reason, "too_few_readings")
	A.eq(RunnerCore.classifyTweenProbe({ targets = P.targets, duration = P.duration, readings = { { 0.1, 0.3, -0.3 } } }).mode, "none")
	A.eq(RunnerCore.classifyTweenProbe({ targets = P.targets, duration = P.duration, readings = {} }).reason, "no_readings")
end

T.sampling_plan = function()
	local p = RunnerCore.samplingPlan(nil, { group = "easing" })
	A.eq(p.mode, "render_last+probes")
	A.eq(p.engineClock, true)
	A.eq(#p.probes, 5)
	local o = RunnerCore.samplingPlan("render_last+probes", { group = "overhead" })
	A.eq(o.mode, "render_last")
	A.eq(o.engineClock, false)
	A.truthy(o.reason, "reason recorded")
	A.eq(RunnerCore.samplingPlan("render_last+probes", { group = "memory_cap" }).mode, "render_last")
	A.eq(RunnerCore.samplingPlan("render_last", { group = "easing" }).mode, "render_last")
	A.raises(function()
		RunnerCore.samplingPlan("heartbeat_only", { group = "easing" })
	end, "SamplingMode")
end

return T
