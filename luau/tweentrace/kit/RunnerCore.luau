--!nonstrict
--[[
Engine-free parts of the runner, so they can be tested offline under Lune.

  RunnerCore.expectedFrames(dump, trackInfo, segments, getValue)
      Engine-expected easing for EVERY rendered frame inside each tween's
      active window (not only on change rows). getValue is
      TweenService:GetValue in Roblox (injected, so tests can pass a fake).
      Returns rows {segId, frame, t, alpha, eased}; the analyzer turns them
      into values with the segment's from/to.

  RunnerCore.newFrameTimer(bind, clock)
      A minimal frame timer that does not use the recorder: it only stores
      clock() and the engine dt per rendered frame. bind(fn) must return an
      unbind function. Used for every overhead run, so the recorder-off
      baseline and the loaded runs are timed the same way.

  RunnerCore.offDump(run, meta)
      The dump for a run with the recorder OFF (never created, never bound).
]]

local RunnerCore = {}

-- The window of a segment: frames with play_t < t <= the next play on the
-- same object and property (or the end of recording), and before the
-- overflow frame (that frame may be partially recorded).
function RunnerCore.expectedFrames(dump, trackInfo, segments, getValue)
	local tracked = {}
	for _, info in trackInfo do
		for _, p in info.props do
			tracked[info.object .. "\0" .. p] = true
		end
	end
	local frames = {}
	for _, row in dump.rows do
		if row[1] == "F" and (dump.overflow_frame == nil or row[2] < dump.overflow_frame) then
			table.insert(frames, row)
		end
	end
	local out = {}
	for _, seg in segments do
		if seg.expect and tracked[seg.object .. "\0" .. seg.property] then
			local winEnd = math.huge
			for _, other in segments do
				if other ~= seg and other.object == seg.object and other.property == seg.property and other.play_t > seg.play_t then
					winEnd = math.min(winEnd, other.play_t)
				end
			end
			for _, fr in frames do
				local t = fr[3]
				if t > seg.play_t and t <= winEnd then
					local tt = t
					local stopAt = seg.cancel_t or seg.superseded_t
					if stopAt and tt > stopAt then
						tt = stopAt
					end
					local alpha = math.clamp((tt - seg.play_t - seg.delay) / seg.duration, 0, 1)
					table.insert(out, { seg.id, fr[2], t, alpha, getValue(alpha, seg.style, seg.direction) })
				end
			end
		end
	end
	return out
end

-- ---------------------------------------------------------------- frame-step time base
--[[
The engine's own tween time base, as measured on desktop Studio 0.751
(2026-12-16, session 6b22d930d181; docs/measurements/tweentrace-timing.md):

  * a tween's clock starts at the timestamp of the rendered frame in which
    Play() was called (S_p: the last main-sampler frame at or before play_t),
    not at the os.clock() reading taken next to Play() in Heartbeat;
  * the value read by the main sampler in frame k is the tween evaluated at
    the PREVIOUS frame's sample time S_(k-1), so elapsed(k) = S_(k-1) - S_p;
  * a TweenInfo delay ends at the first step whose elapsed time reaches the
    delay, and the movement restarts from zero at that step (the overshoot
    is dropped: elapsed_move(k) = S_(k-1) - S_(j-1), j = that step);
  * after Cancel() or a superseding Play() at stop_t, frames whose previous
    sample is later than stop_t keep the last value.

No parameter is fitted to the recorded values: every time comes from the
frame rows. Returns {frame, t, elapsed, alpha} per window frame, or {} when no
frame precedes the Play() call (no anchor).
]]
function RunnerCore.frameStepTimes(frames, seg, winEnd)
	local anchor = nil
	for _, fr in frames do
		if fr[3] <= seg.play_t then
			anchor = fr[3]
		end
	end
	local out = {}
	if anchor == nil then
		return out
	end
	local delay = seg.delay or 0
	local stopAt = seg.cancel_t or seg.superseded_t
	local prevS = anchor
	local moveAnchor = nil
	local last = 0
	for _, fr in frames do
		local t = fr[3]
		if t > seg.play_t and t <= winEnd then
			local elapsed
			if stopAt ~= nil and prevS > stopAt then
				elapsed = last
			else
				if moveAnchor == nil and prevS - anchor >= delay then
					moveAnchor = prevS
				end
				elapsed = if moveAnchor ~= nil then prevS - moveAnchor else 0
			end
			last = elapsed
			table.insert(out, { fr[2], t, elapsed, math.clamp(elapsed / seg.duration, 0, 1) })
			prevS = t
		end
	end
	return out
end

-- Engine-expected easing on the frame-step time base, one row per window
-- frame: {segId, frame, t, alpha, eased, elapsed}. Same windows and skips as
-- expectedFrames.
function RunnerCore.expectedFramesFrameStep(dump, trackInfo, segments, getValue)
	local tracked = {}
	for _, info in trackInfo do
		for _, p in info.props do
			tracked[info.object .. "\0" .. p] = true
		end
	end
	local frames = {}
	for _, row in dump.rows do
		if row[1] == "F" and (dump.overflow_frame == nil or row[2] < dump.overflow_frame) then
			table.insert(frames, row)
		end
	end
	local out = {}
	for _, seg in segments do
		if seg.expect and tracked[seg.object .. "\0" .. seg.property] then
			local winEnd = math.huge
			for _, other in segments do
				if other ~= seg and other.object == seg.object and other.property == seg.property and other.play_t > seg.play_t then
					winEnd = math.min(winEnd, other.play_t)
				end
			end
			for _, e in RunnerCore.frameStepTimes(frames, seg, winEnd) do
				table.insert(out, { seg.id, e[1], e[2], e[4], getValue(e[4], seg.style, seg.direction), e[3] })
			end
		end
	end
	return out
end

-- ---------------------------------------------------------------- sampling modes
--[[
  render_last          the v0 sampler only: one read per rendered frame at
                       BindToRenderStep(Last), os.clock stamps.
  render_last+probes   the same main sampler (scores are taken from it) plus
                       the engine game clock time() on every frame row and
                       probe reads of the first tracked property at other
                       events of the frame (RenderStep:First, PreAnimation,
                       PreSimulation, PostSimulation, Changed).
Overhead and memory_cap scenarios always run render_last, so the overhead
numbers are measured exactly as before and the row cap test is unchanged.
]]
RunnerCore.SAMPLING_MODES = {
	render_last = { probes = {}, engineClock = false },
	["render_last+probes"] = { probes = { "RenderStep:First", "PreAnimation", "PreSimulation", "PostSimulation", "Changed" }, engineClock = true },
}
RunnerCore.DEFAULT_SAMPLING_MODE = "render_last+probes"
RunnerCore.PLAIN_GROUPS = { overhead = true, memory_cap = true }

function RunnerCore.samplingPlan(mode: string?, sc)
	local requested = mode or RunnerCore.DEFAULT_SAMPLING_MODE
	if RunnerCore.SAMPLING_MODES[requested] == nil then
		error("TweenTrace runner: SamplingMode must be render_last or render_last+probes, got " .. tostring(requested))
	end
	local effective, reason = requested, nil
	if RunnerCore.PLAIN_GROUPS[sc.group] or sc.recorder == "off" then
		effective = "render_last"
		reason = if requested ~= effective then "plain sampler for group " .. tostring(sc.group) else nil
	end
	local m = RunnerCore.SAMPLING_MODES[effective]
	return { requested = requested, mode = effective, reason = reason, probes = table.clone(m.probes), engineClock = m.engineClock }
end

-- ---------------------------------------------------------------- tween rounding probe
--[[
How the engine stores a fractional UDim offset that a TWEEN writes (v2 probe,
stream tt-probe, 2026-12-16).

Why v2: the v1 probe (Linear 1 s tweens to +-1/+-2 in a DISABLED ScreenGui
whose frames got their tweens before they were parented, read twice) read 0 on
all eight reads in the second real run (session 6b2301951212, elapsed 0.51 s
and 0.88 s): the tween never moved, so its classifier rightly said "unknown"
and the analyzer fell back to the constructor probe (trunc), the wrong code
path. v2 builds its objects like the scenarios do (enabled ScreenGui, parented
before Create, a few frames to settle, Play() from Heartbeat), reads the value
on EVERY rendered frame at RenderStep Last (the main sampler's slot), and keeps
the raw readings in the dump so the analyzer can classify them itself.

Targets +3 and -3 px over 1 s (3 px/s): along the way the exact value passes
through fractional parts below and above .5 for both signs, where round,
floor, ceil and trunc predict different integers:
  +n.25: ceil differs;  +n.75: floor = trunc differ from round = ceil;
  -n.75: ceil = trunc differ from round = floor;  -n.25: floor differs.

readings = { {elapsed, v1, v2, ...}, ... }: elapsed is the frame_step time
S_(k-1) - S_p (docs/measurements/tweentrace-timing.md), v_i the offset read for
target i in frame k. A reading counts only when every rule is constant over
[x(elapsed - TIME_MARGIN), x(elapsed + TIME_MARGIN)] widened by PX_MARGIN
(0.05 px is one 60 fps frame at 3 px/s, so even a one-frame error in the time
model cannot flip a counted reading). The result is a rule only when exactly
one rule fits EVERY counted reading, at least MIN_READINGS were counted, and
every other rule is contradicted by at least MIN_REFUTING of them.
]]
RunnerCore.TWEEN_ROUNDERS = { "round", "floor", "ceil", "trunc" }
RunnerCore.TWEEN_PROBE = {
	version = 2,
	targets = { 3, -3 },
	duration = 1.0,
	timeMargin = 0.002,
	pxMargin = 0.05,
	minReadings = 20,
	minRefuting = 3,
}

-- samples = { {t, v1, v2, ...}, ... } in frame order (t = os.clock at the
-- RenderStep Last sampler), playT = os.clock read next to Play(). Returns the
-- readings of the frames after Play() on the frame_step base, or {} and false
-- when no sample precedes Play() (no anchor).
function RunnerCore.tweenProbeReadings(samples, playT: number)
	local anchor = nil
	for _, s in samples do
		if s[1] <= playT then
			anchor = s[1]
		end
	end
	local out = {}
	if anchor == nil then
		return out, false
	end
	local prev = anchor
	for _, s in samples do
		if s[1] > playT then
			local r = { prev - anchor }
			for i = 2, #s do
				r[i] = s[i]
			end
			table.insert(out, r)
			prev = s[1]
		end
	end
	return out, true
end

-- probe = { targets, duration, readings }. Returns
-- { mode, reason, readings, counted, moved, matches = {rule = n}, refuting = {rule = n} }.
-- mode: "round" (nearest; ties not measured), "floor", "ceil", "trunc",
-- "none" (fractional values kept), "not_moving" (no reading ever left the
-- start value) or "unknown" (reason says why).
function RunnerCore.classifyTweenProbe(probe)
	local P = RunnerCore.TWEEN_PROBE
	local targets, dur = probe.targets, probe.duration
	local res = { mode = "unknown", reason = nil, readings = #(probe.readings or {}), counted = 0, moved = 0, matches = {}, refuting = {} }
	for _, name in RunnerCore.TWEEN_ROUNDERS do
		res.matches[name] = 0
		res.refuting[name] = 0
	end
	if type(targets) ~= "table" or type(dur) ~= "number" or dur <= 0 or res.readings == 0 then
		res.reason = "no_readings"
		return res
	end
	local function x(target, e)
		return target * math.clamp(e / dur, 0, 1)
	end
	for _, r in probe.readings do
		local e = r[1]
		for i, target in targets do
			local v = r[i + 1]
			if type(v) ~= "number" then
				continue
			end
			if v ~= math.floor(v) then
				res.mode, res.reason = "none", "fractional value read"
				return res
			end
			if v ~= 0 then
				res.moved += 1
			end
			local a, b = x(target, e - P.timeMargin), x(target, e + P.timeMargin)
			local lo, hi = math.min(a, b) - P.pxMargin, math.max(a, b) + P.pxMargin
			local stable = true
			for _, name in RunnerCore.TWEEN_ROUNDERS do
				local fn = RunnerCore.ROUNDERS[name]
				if fn(lo) ~= fn(hi) then
					stable = false
					break
				end
			end
			if stable then
				res.counted += 1
				local xe = x(target, e)
				for _, name in RunnerCore.TWEEN_ROUNDERS do
					if RunnerCore.ROUNDERS[name](xe) == v then
						res.matches[name] += 1
					else
						res.refuting[name] += 1
					end
				end
			end
		end
	end
	if res.moved == 0 then
		res.mode, res.reason = "not_moving", "no reading left the start value"
		return res
	end
	if res.counted < P.minReadings then
		res.reason = "too_few_readings"
		return res
	end
	local fits = {}
	for _, name in RunnerCore.TWEEN_ROUNDERS do
		if res.refuting[name] == 0 then
			table.insert(fits, name)
		end
	end
	if #fits == 0 then
		res.reason = "no_rule_fits_every_reading"
		return res
	end
	if #fits > 1 then
		res.reason = "ambiguous"
		return res
	end
	for _, name in RunnerCore.TWEEN_ROUNDERS do
		if name ~= fits[1] and res.refuting[name] < P.minRefuting then
			res.reason = "not_discriminating"
			return res
		end
	end
	res.mode = fits[1]
	return res
end

function RunnerCore.newFrameTimer(bind, clock)
	local ts, dts, n = {}, {}, 0
	local unbind = bind(function(dt: number)
		n += 1
		ts[n] = clock()
		dts[n] = dt
	end)
	local stopped = false
	return {
		stop = function()
			if not stopped then
				stopped = true
				unbind()
			end
			return { t = ts, dt = dts, n = n, source = "runner minimal frame timer" }
		end,
	}
end

function RunnerCore.offDump(run: string, meta)
	return {
		schema = "tig.tweentrace-dump/v0",
		tool = "tweentrace",
		tool_version = "0.0.0",
		run = run,
		meta = meta,
		clock = "os.clock",
		step_event = "none (recorder off)",
		recorder = "off",
		overflow = false,
		marks_rejected = 0,
		tracks = {},
		rows = {},
	}
end

-- Offsets fed to the rounding probe, and the rounding rules it can tell apart.
RunnerCore.PROBE_OFFSETS = { 0.3, 0.5, 0.7, 1.5, 2.5, -0.3, -0.5, -0.7, -1.5, -2.5 }

local function roundHalfEven(x: number): number
	local f = math.floor(x)
	local d = x - f
	if d > 0.5 then
		return f + 1
	elseif d < 0.5 then
		return f
	end
	return if f % 2 == 0 then f else f + 1
end

RunnerCore.ROUNDERS = {
	round = function(x)
		return math.floor(x + 0.5)
	end,
	round_half_away = function(x)
		return if x >= 0 then math.floor(x + 0.5) else -math.floor(-x + 0.5)
	end,
	round_half_even = roundHalfEven,
	floor = math.floor,
	ceil = math.ceil,
	trunc = function(x)
		return if x >= 0 then math.floor(x) else -math.floor(-x)
	end,
}
RunnerCore.ROUNDER_ORDER = { "round", "round_half_away", "round_half_even", "floor", "ceil", "trunc" }

-- Given {input, readBack} pairs (an Offset written then read back), returns
-- the name of the single rounding rule that explains all of them, or
-- "unknown" ("none" when every value read back unchanged: no rounding).
function RunnerCore.classifyRounding(pairs): string
	local exact = true
	for _, p in pairs do
		if p[2] ~= p[1] then
			exact = false
		end
	end
	if exact then
		return "none"
	end
	local found = nil
	for _, name in RunnerCore.ROUNDER_ORDER do
		local fn = RunnerCore.ROUNDERS[name]
		local all = true
		for _, p in pairs do
			if fn(p[1]) ~= p[2] then
				all = false
				break
			end
		end
		if all then
			if found then
				return "unknown"
			end
			found = name
		end
	end
	return found or "unknown"
end

-- Writes each probe offset with setOffset(x) and reads it back with
-- getOffset(); returns {pairs, mode}.
function RunnerCore.probeRounding(setOffset, getOffset)
	local pairs = {}
	for _, x in RunnerCore.PROBE_OFFSETS do
		setOffset(x)
		table.insert(pairs, { x, getOffset() })
	end
	return { pairs = pairs, mode = RunnerCore.classifyRounding(pairs) }
end

-- ---------------------------------------------------------------- session lines
--[[
Control lines printed to Output (one per line, no spaces, never matching
"TTRACE|" so chunk readers ignore them):
  TTRACE-START|<session>|<n scenarios>|<device_class>|<groups>
  TTRACE-PROGRESS|<session>|<i>/<n>|<scenario id>|ok|<run id>|<chunks>
  TTRACE-PROGRESS|<session>|<i>/<n>|<scenario id>|failed|<run id>|0
  TTRACE-DONE|<session>|<n scenarios>|<total chunks of ok scenarios>
The collector waits for TTRACE-DONE, then checks that every ok scenario's
chunks are present and that their count equals <total chunks>.
]]

local function clean(s: string): string
	return (string.gsub(tostring(s), "[^%w_%-%.,]", "_"))
end

function RunnerCore.startLine(session: string, n: number, deviceClass: string, groups: string): string
	return string.format("TTRACE-START|%s|%d|%s|%s", clean(session), n, clean(deviceClass), clean(groups))
end

function RunnerCore.progressLine(session: string, i: number, n: number, scenarioId: string, ok: boolean, runId: string, chunks: number): string
	return string.format("TTRACE-PROGRESS|%s|%d/%d|%s|%s|%s|%d", clean(session), i, n, clean(scenarioId), if ok then "ok" else "failed", clean(runId), if ok then chunks else 0)
end

function RunnerCore.doneLine(session: string, n: number, totalChunks: number): string
	return string.format("TTRACE-DONE|%s|%d|%d", clean(session), n, totalChunks)
end

-- Desktop runs every group; emulator and phone passes run the shorter set.
function RunnerCore.defaultGroups(deviceClass: string): string
	return if deviceClass == "desktop-studio" then "all" else "representative"
end

-- Cleans up after a scenario that errored part-way: stops the recorder and
-- the frame timer, cancels tweens, destroys the ScreenGui. Every step is
-- protected, so one failing step cannot skip the others. Returns the number
-- of steps that raised.
function RunnerCore.cleanup(ctx): number
	local failures = 0
	local function try(fn)
		local ok = pcall(fn)
		if not ok then
			failures += 1
		end
	end
	if ctx.rec then
		try(function()
			ctx.rec:stop()
		end)
	end
	if ctx.timer then
		try(function()
			ctx.timer.stop()
		end)
	end
	for _, tween in ctx.tweens or {} do
		try(function()
			tween:Cancel()
		end)
	end
	if ctx.gui then
		try(function()
			ctx.gui:Destroy()
		end)
	end
	return failures
end

return RunnerCore
