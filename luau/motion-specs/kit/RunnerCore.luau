--!nonstrict
--[[
RunnerCore: the cases of the motion-specs Studio check kit, written against a
small `env` so the same code runs in Play mode (kit/Runner.client.luau, real
TweenService) and offline in Lune with a simulated engine
(tests/test_kit_core.luau).

The kit measures engine behaviour that src/Motion.luau relies on but that no
offline test can show (README "Not run in the engine", "Studio check still to
do"). Every case prints exactly one verdict line:

  MSKIT|<case>|PASS|<key=value ...>
  MSKIT|<case>|FAIL|<key=value ...> problems=<text; text>

(problems, when present, is always the LAST field and may contain spaces), a
case may print INFO lines before its verdict:

  MSKIT|<case>|INFO|<key=value ...>

and the run is framed by

  MSKIT|_start|INFO|session=<id> kit=<ver> motion=<ver> engine=<ver> cases=<a,b,...>
  MSKIT|_done|INFO|session=<id> passed=<n> failed=<m>

Timing is reported, not asserted: times are measured with env.now() around
waits that resume on a frame, so they carry a frame of jitter. A case only
FAILs on timing when the measurement it needs could not be made (for example
the interrupting tween started after the step it was meant to interrupt).

env:
  adapter            Motion adapter, or nil for Motion's default (TweenService)
  motionEnv          the env table for Motion.new, or nil (Roblox datatypes)
  udim2(xs, xo, ys, yo) -> UDim2      color3(r, g, b) -> Color3
  newFrame(name, props) -> Frame       (in its own ScreenGui; props applied)
  dispose(frame)
  plainTween(instance, fields, goals) -> Tween   (TweenService:Create; `fields`
      as Motion passes them: Time, EasingStyle, EasingDirection, RepeatCount,
      Reverses, DelayTime, style and direction as enum NAMES)
  now() -> seconds    waitSeconds(s)    waitFrames(n)
  onFrame(fn) -> stop()                 (fn runs once per rendered frame)
  engineVersion() -> string
  emit(line)
]]

local RunnerCore = {}

RunnerCore.KIT_VERSION = "0.1.0"
RunnerCore.PREFIX = "MSKIT"
RunnerCore.END_WAIT_SECONDS = 5 -- how long a case waits for its handles and tweens to end

-- The first four are the checks README.md asks for; the last two run the real
-- `button.press` (two chained steps) through the same two questions.
RunnerCore.CASES = {
	"tween_conflict",
	"delayed_start_value",
	"two_motion_instances",
	"completion",
	"chain_completion",
	"tween_conflict_chain",
}

local function clean(s: string): string
	s = string.gsub(tostring(s), "[|\r\n]", "/")
	return s
end

-- "Enum.PlaybackState.Cancelled" / "Cancelled" / nil -> "Cancelled" / "none"
local function stateName(st): string
	if st == nil then
		return "none"
	end
	local s = string.gsub(tostring(st), "^Enum%.PlaybackState%.", "")
	return s
end
RunnerCore.stateName = stateName

local function num(n: number): string
	if n == math.floor(n) and math.abs(n) < 1e15 then
		return string.format("%d", n)
	end
	return string.format("%.9g", n)
end

local function compsText(c: { number }): string
	local parts = table.create(#c)
	for i, v in c do
		parts[i] = num(v)
	end
	return table.concat(parts, ",")
end

local function sameComps(a: { number }, b: { number }): boolean
	if #a ~= #b then
		return false
	end
	for i = 1, #a do
		if a[i] ~= b[i] then
			return false
		end
	end
	return true
end

local function secs(t: number?): string
	if t == nil then
		return "none"
	end
	return string.format("%.3f", t)
end

local LINEAR = function(time: number, delay: number?)
	return {
		Time = time,
		EasingStyle = "Linear",
		EasingDirection = "In",
		RepeatCount = 0,
		Reverses = false,
		DelayTime = delay or 0,
	}
end

-- ------------------------------------------------------------- case context

local function newCtx(env, Motion, tokens)
	local ctx = { env = env, Motion = Motion, tokens = tokens, problems = {}, info = {}, frames = {} }

	function ctx.expect(cond, msg: string)
		if not cond then
			table.insert(ctx.problems, msg)
		end
		return cond
	end

	function ctx.put(key: string, value)
		table.insert(ctx.info, key .. "=" .. string.gsub(clean(tostring(value)), "%s", "_"))
	end

	function ctx.frame(name: string, props)
		local f = env.newFrame(name, props)
		table.insert(ctx.frames, f)
		return f
	end

	function ctx.motion()
		return Motion.new(tokens, env.adapter, env.motionEnv)
	end

	-- Records the states a tween's Completed event fires with, and when.
	function ctx.watch(tween, t0: number)
		local rec = { events = {}, at = nil }
		tween.Completed:Connect(function(st)
			table.insert(rec.events, stateName(st))
			if rec.at == nil then
				rec.at = env.now() - t0
			end
		end)
		return rec
	end

	function ctx.finished(handle, t0: number)
		local rec = { reason = nil, at = nil }
		handle:finished(function(state)
			rec.reason = state
			rec.at = env.now() - t0
		end)
		return rec
	end

	-- Waits frame by frame until pred() is true or the deadline passes.
	function ctx.waitUntil(pred, seconds: number): boolean
		local deadline = env.now() + seconds
		while not pred() do
			if env.now() >= deadline then
				return false
			end
			env.waitFrames(1)
		end
		return true
	end

	function ctx.comps(kind: string, value): { number }
		return Motion.components(kind, value)
	end

	function ctx.motionSpec(name: string)
		local m = tokens.motions[name]
		assert(m, "kit tokens have no motion " .. name)
		return m
	end

	return ctx
end

local function eventsText(rec): string
	if #rec.events == 0 then
		return "none"
	end
	return table.concat(rec.events, ",")
end

-- ------------------------------------------------------------- cases

local CASE_FUNCS = {}

-- 1. A plain TweenService tween started by other code on the same property,
-- mid-way through a Motion step: the engine's "Tween Conflict" rule should
-- cancel the step tween; Motion should then end the handle `interrupted`.
CASE_FUNCS.tween_conflict = function(ctx)
	local env = ctx.env
	local frame = ctx.frame("KitConflict", { Size = env.udim2(0, 200, 0, 100) })
	local motion = ctx.motion()
	local t0 = env.now()
	local handle = motion:play("kit.grow", frame)
	local step = handle.tweens[1]
	local stepRec = ctx.watch(step.tween, t0)
	local fin = ctx.finished(handle, t0)

	env.waitSeconds(0.3) -- mid-way through the 0.6 s step
	local plainAt = env.now() - t0
	ctx.put("plain_at", secs(plainAt))
	ctx.put("size_at_plain", compsText(ctx.comps("udim2", frame.Size)))
	if not ctx.expect(handle.state == "playing" and #stepRec.events == 0, "timing: the step had ended (" .. eventsText(stepRec) .. ") before the plain tween started") then
		return
	end
	local plainGoal = env.udim2(0, 120, 0, 60)
	local plain = env.plainTween(frame, LINEAR(0.3), { Size = plainGoal })
	local plainRec = ctx.watch(plain, t0)
	plain:Play()

	ctx.waitUntil(function()
		return fin.reason ~= nil and #plainRec.events > 0
	end, RunnerCore.END_WAIT_SECONDS)
	env.waitFrames(2)

	local stepState = stateName(step.tween.PlaybackState)
	ctx.put("step_state", stepState)
	ctx.put("step_event", eventsText(stepRec))
	ctx.put("step_event_at", secs(stepRec.at))
	ctx.put("reason", fin.reason or "none")
	ctx.put("finished_at", secs(fin.at))
	ctx.put("plain_event", eventsText(plainRec))
	local final = ctx.comps("udim2", frame.Size)
	ctx.put("final", compsText(final))
	ctx.put("plain_goal", compsText(ctx.comps("udim2", plainGoal)))

	ctx.expect(stepState == "Cancelled", "step tween PlaybackState is " .. stepState .. ", expected Cancelled")
	ctx.expect(stepRec.events[1] == "Cancelled", "step tween Completed fired " .. eventsText(stepRec) .. ", expected Cancelled")
	if fin.reason == nil then
		table.insert(ctx.problems, "handle:finished did not fire within " .. RunnerCore.END_WAIT_SECONDS .. " s")
	else
		ctx.expect(fin.reason == "interrupted", "handle finished " .. fin.reason .. ", expected interrupted")
	end
	ctx.expect(plainRec.events[1] == "Completed", "plain tween ended " .. eventsText(plainRec) .. ", expected Completed")
	ctx.expect(sameComps(final, ctx.comps("udim2", plainGoal)), "final Size " .. compsText(final) .. " is not the plain tween's goal")
end

-- 2. When does a delayed tween read its start value: at Play() or when the
-- delay ends? Size.X.Offset starts at 100; during the 0.2 s delay other code
-- writes 300; the goal is 200. A start read at Play() moves 100 -> 200 (all
-- samples below 200); a read at delay end moves 300 -> 200 (all between 200
-- and 300). Only samples taken while PlaybackState is Playing count.
-- Motion's chained steps (a later step with a delay) assume "delay_end".
CASE_FUNCS.delayed_start_value = function(ctx)
	local env = ctx.env
	local frame = ctx.frame("KitDelayed", { Size = env.udim2(0, 100, 0, 100) })
	local tween = env.plainTween(frame, LINEAR(0.4, 0.2), { Size = env.udim2(0, 200, 0, 100) })
	local samples = {}
	local t0 = env.now()
	local rec = ctx.watch(tween, t0)
	local stop = env.onFrame(function()
		table.insert(samples, { t = env.now() - t0, x = frame.Size.X.Offset, st = stateName(tween.PlaybackState) })
	end)
	tween:Play()
	env.waitSeconds(0.05)
	local writeAt = env.now() - t0
	local stateAtWrite = stateName(tween.PlaybackState)
	frame.Size = env.udim2(0, 300, 0, 100)
	ctx.waitUntil(function()
		return #rec.events > 0
	end, RunnerCore.END_WAIT_SECONDS)
	env.waitFrames(1)
	stop()

	local below, above, at300, playing, delayedAfterWrite, heldOnB = 0, 0, 0, 0, 0, 0
	local firstPlaying = nil
	for _, s in samples do
		if s.t > writeAt then
			if s.st == "Playing" then
				playing += 1
				firstPlaying = firstPlaying or s
				-- 300 is both the written value and a delay-end start at
				-- alpha 0 (or a frame sampled before the first update): it
				-- says nothing, so it is counted apart
				if s.x < 200 then
					below += 1
				elseif s.x > 200 and s.x < 300 then
					above += 1
				elseif s.x == 300 then
					at300 += 1
				end
			elseif s.st == "Delayed" then
				delayedAfterWrite += 1
				if s.x == 300 then
					heldOnB += 1
				end
			end
		end
	end
	local observed
	if below > 0 and above > 0 then
		observed = "mixed"
	elseif below > 0 then
		observed = "play"
	elseif above > 0 then
		observed = "delay_end"
	else
		observed = "unclear"
	end
	local finalX = frame.Size.X.Offset

	ctx.put("observed", observed)
	ctx.put("write_at", secs(writeAt))
	ctx.put("state_at_write", stateAtWrite)
	ctx.put("samples", #samples)
	ctx.put("playing_samples", playing)
	ctx.put("below_200", below)
	ctx.put("above_200", above)
	ctx.put("playing_at_300", at300)
	ctx.put("delayed_after_write", delayedAfterWrite)
	ctx.put("held_300_in_delay", heldOnB)
	ctx.put("first_playing", if firstPlaying then (secs(firstPlaying.t) .. "s:" .. num(firstPlaying.x)) else "none")
	ctx.put("end_event", eventsText(rec))
	ctx.put("final_x", num(finalX))
	ctx.env.emit(RunnerCore.PREFIX .. "|delayed_start_value|INFO|" .. clean(table.concat(ctx.info, " ")))
	ctx.info = { "observed=" .. observed } -- the verdict line repeats only the answer

	if not ctx.expect(stateAtWrite == "Delayed", "timing: the write landed at " .. secs(writeAt) .. " s with the tween " .. stateAtWrite .. ", not Delayed; re-run") then
		return
	end
	ctx.expect(rec.events[1] == "Completed", "tween ended " .. eventsText(rec) .. ", expected Completed")
	ctx.expect(finalX == 200, "final X offset " .. num(finalX) .. ", expected 200")
	ctx.expect(observed == "delay_end", "observed=" .. observed .. ": Motion's chained steps assume the start value is read when the delay ends")
end

-- 3. Two Motion objects on the same property: they do not supersede each
-- other (only handles of one Motion do), so the engine's conflict rule must
-- cancel the first one's step, which then ends `interrupted`.
CASE_FUNCS.two_motion_instances = function(ctx)
	local env = ctx.env
	local frame = ctx.frame("KitTwoMotions", { Size = env.udim2(0, 200, 0, 100) })
	local a, b = ctx.motion(), ctx.motion()
	local t0 = env.now()
	local ha = a:play("kit.grow", frame)
	local stepA = ha.tweens[1]
	local recA = ctx.watch(stepA.tween, t0)
	local finA = ctx.finished(ha, t0)
	env.waitSeconds(0.3)
	local bAt = env.now() - t0
	ctx.put("second_at", secs(bAt))
	if not ctx.expect(ha.state == "playing" and #recA.events == 0, "timing: the first motion had ended (" .. eventsText(recA) .. ") before the second played") then
		return
	end
	local hb = b:play("kit.shrink", frame)
	local stepB = hb.tweens[1]
	local finB = ctx.finished(hb, t0)
	ctx.waitUntil(function()
		return finA.reason ~= nil and finB.reason ~= nil
	end, RunnerCore.END_WAIT_SECONDS)
	env.waitFrames(2)

	local stateA = stateName(stepA.tween.PlaybackState)
	local final = ctx.comps("udim2", frame.Size)
	local goalB = ctx.comps("udim2", stepB.goal)
	ctx.put("first_step_state", stateA)
	ctx.put("first_step_event", eventsText(recA))
	ctx.put("first_reason", finA.reason or "none")
	ctx.put("first_finished_at", secs(finA.at))
	ctx.put("second_reason", finB.reason or "none")
	ctx.put("second_finished_at", secs(finB.at))
	ctx.put("final", compsText(final))

	ctx.expect(stateA == "Cancelled", "first step PlaybackState is " .. stateA .. ", expected Cancelled")
	if finA.reason == nil then
		table.insert(ctx.problems, "first handle:finished did not fire within " .. RunnerCore.END_WAIT_SECONDS .. " s")
	else
		ctx.expect(finA.reason == "interrupted", "first handle finished " .. finA.reason .. ", expected interrupted")
	end
	ctx.expect(finB.reason == "completed", "second handle finished " .. tostring(finB.reason or "none") .. ", expected completed")
	ctx.expect(sameComps(final, goalB), "final Size " .. compsText(final) .. " is not the second motion's goal " .. compsText(goalB))
	ctx.expect(sameComps(goalB, ctx.motionSpec("kit.shrink").steps[1].to), "the second motion's goal is not the spec value")
end

-- 4. A normal play: `completed`, every step tween Completed, and every end
-- value equal to the spec's value exactly (spec values are float32-exact).
CASE_FUNCS.completion = function(ctx)
	local env = ctx.env
	local frame = ctx.frame("KitComplete", {
		Size = env.udim2(0, 200, 0, 100),
		BackgroundTransparency = 0,
		BackgroundColor3 = env.color3(1, 1, 1),
	})
	local motion = ctx.motion()
	local t0 = env.now()
	local handle = motion:play("kit.complete", frame)
	local fin = ctx.finished(handle, t0)
	ctx.waitUntil(function()
		return fin.reason ~= nil
	end, RunnerCore.END_WAIT_SECONDS)
	env.waitFrames(2)
	ctx.put("reason", fin.reason or "none")
	ctx.put("finished_at", secs(fin.at))
	ctx.put("spec_end", "0.400")
	ctx.expect(fin.reason == "completed", "handle finished " .. tostring(fin.reason or "none") .. ", expected completed")
	for i, s in ctx.motionSpec("kit.complete").steps do
		local p = handle.tweens[i]
		local st = stateName(p.tween.PlaybackState)
		local got = ctx.comps(s.kind, frame[s.property])
		ctx.put(s.property, compsText(got))
		ctx.expect(st == "Completed", s.property .. " tween is " .. st .. ", expected Completed")
		ctx.expect(sameComps(got, s.to), s.property .. " ended " .. compsText(got) .. ", spec " .. compsText(s.to))
		ctx.expect(sameComps(got, ctx.comps(s.kind, p.goal)), s.property .. " differs from the goal Motion built")
	end
end

-- 5. The real `button.press` (shrink by 4 px, then a delayed step restores
-- it): completes and returns to the exact rest Size. The per-frame range is
-- reported: a jump instead of an eased restore would show a start read at Play().
CASE_FUNCS.chain_completion = function(ctx)
	local env = ctx.env
	local frame = ctx.frame("KitPress", { Size = env.udim2(0, 200, 0, 100) })
	local motion = ctx.motion()
	local minX, maxX, frames = math.huge, -math.huge, 0
	local t0 = env.now()
	local stop = env.onFrame(function()
		local x = frame.Size.X.Offset
		frames += 1
		minX = math.min(minX, x)
		maxX = math.max(maxX, x)
	end)
	local handle = motion:play("button.press", frame)
	local fin = ctx.finished(handle, t0)
	ctx.waitUntil(function()
		return fin.reason ~= nil
	end, RunnerCore.END_WAIT_SECONDS)
	env.waitFrames(2)
	stop()
	local final = ctx.comps("udim2", frame.Size)
	ctx.put("reason", fin.reason or "none")
	ctx.put("finished_at", secs(fin.at))
	ctx.put("spec_end", "0.200")
	ctx.put("frames", frames)
	ctx.put("min_x", if frames > 0 then num(minX) else "none")
	ctx.put("max_x", if frames > 0 then num(maxX) else "none")
	ctx.put("final", compsText(final))
	ctx.expect(fin.reason == "completed", "handle finished " .. tostring(fin.reason or "none") .. ", expected completed")
	for i, p in handle.tweens do
		local st = stateName(p.tween.PlaybackState)
		ctx.expect(st == "Completed", "step " .. i .. " tween is " .. st .. ", expected Completed")
	end
	ctx.expect(sameComps(final, { 0, 200, 0, 100 }), "final Size " .. compsText(final) .. ", expected the rest Size 0,200,0,100")
end

-- 6. `button.press` interrupted by a plain tween during step 1, before step 2
-- starts (Motion 0.1.0+ has not played step 2 yet: it is scheduled; Motion
-- 0.0.0 had played it with a DelayTime, which in Studio 0.751 cancelled step
-- 1 at once, session d784fb8e). Motion's documented expectation: the handle
-- ends `interrupted`. Reported, not judged: whether step 2 later started
-- anyway and took the property back from the plain tween.
CASE_FUNCS.tween_conflict_chain = function(ctx)
	local env = ctx.env
	local frame = ctx.frame("KitPressConflict", { Size = env.udim2(0, 200, 0, 100) })
	local motion = ctx.motion()
	local t0 = env.now()
	local handle = motion:play("button.press", frame)
	local s1, s2 = handle.tweens[1], handle.tweens[2]
	local rec1, rec2 = ctx.watch(s1.tween, t0), ctx.watch(s2.tween, t0)
	local fin = ctx.finished(handle, t0)
	env.waitSeconds(0.03) -- inside step 1 (0.08 s)
	local plainAt = env.now() - t0
	ctx.put("plain_at", secs(plainAt))
	if not ctx.expect(#rec1.events == 0 and handle.state == "playing", "timing: step 1 had ended (" .. eventsText(rec1) .. ") at " .. secs(plainAt) .. " s, before the plain tween; re-run") then
		return
	end
	ctx.put("step2_state_at_plain", stateName(s2.tween.PlaybackState))
	local plainGoal = env.udim2(0, 120, 0, 60)
	local plain = env.plainTween(frame, LINEAR(0.3), { Size = plainGoal })
	local plainRec = ctx.watch(plain, t0)
	plain:Play()
	ctx.waitUntil(function()
		return fin.reason ~= nil and #plainRec.events > 0 and env.now() - t0 > 0.5
	end, RunnerCore.END_WAIT_SECONDS)
	env.waitFrames(2)

	local final = ctx.comps("udim2", frame.Size)
	local owner = "other"
	if sameComps(final, ctx.comps("udim2", plainGoal)) then
		owner = "plain"
	elseif sameComps(final, ctx.comps("udim2", s2.goal)) then
		owner = "motion_step2"
	end
	ctx.put("step1_state", stateName(s1.tween.PlaybackState))
	ctx.put("step1_event", eventsText(rec1))
	ctx.put("step2_state", stateName(s2.tween.PlaybackState))
	ctx.put("step2_event", eventsText(rec2))
	ctx.put("plain_event", eventsText(plainRec))
	ctx.put("reason", fin.reason or "none")
	ctx.put("finished_at", secs(fin.at))
	ctx.put("final", compsText(final))
	ctx.put("final_owner", owner)

	ctx.expect(stateName(s1.tween.PlaybackState) == "Cancelled", "step 1 tween is " .. stateName(s1.tween.PlaybackState) .. ", expected Cancelled")
	if fin.reason == nil then
		table.insert(ctx.problems, "handle:finished did not fire within " .. RunnerCore.END_WAIT_SECONDS .. " s")
	else
		ctx.expect(fin.reason == "interrupted", "handle finished " .. fin.reason .. ", expected interrupted")
	end
end

-- ------------------------------------------------------------- driver

local function runOne(Motion, tokens, env, name: string): string
	local ctx = newCtx(env, Motion, tokens)
	local ok, err = pcall(CASE_FUNCS[name], ctx)
	if not ok then
		table.insert(ctx.problems, "error: " .. tostring(err))
	end
	for _, f in ctx.frames do
		pcall(env.dispose, f)
	end
	local verdict = (#ctx.problems == 0) and "PASS" or "FAIL"
	local details = table.clone(ctx.info)
	if #ctx.problems > 0 then
		table.insert(details, "problems=" .. table.concat(ctx.problems, "; "))
	end
	env.emit(RunnerCore.PREFIX .. "|" .. name .. "|" .. verdict .. "|" .. clean(table.concat(details, " ")))
	return verdict
end

-- Runs the selected cases (default: all, in CASES order). Returns passed, failed.
-- opts: session (string), cases ({string}? unknown names raise).
function RunnerCore.run(Motion, tokens, env, opts)
	opts = opts or {}
	local wanted = opts.cases
	if wanted ~= nil then
		for _, n in wanted do
			if CASE_FUNCS[n] == nil then
				error("RunnerCore.run: unknown case '" .. tostring(n) .. "'", 2)
			end
		end
	end
	local selected = {}
	for _, name in RunnerCore.CASES do
		if wanted == nil or table.find(wanted, name) then
			table.insert(selected, name)
		end
	end
	local session = string.gsub(clean(opts.session or tostring(math.floor(env.now() * 1000))), "%s", "_")
	local okV, engine = pcall(env.engineVersion)
	env.emit(string.format(
		"%s|_start|INFO|session=%s kit=%s motion=%s engine=%s cases=%s",
		RunnerCore.PREFIX,
		session,
		RunnerCore.KIT_VERSION,
		clean(tostring(Motion.VERSION)),
		string.gsub(clean(if okV then tostring(engine) else "unknown"), "%s", "_"),
		table.concat(selected, ",")
	))
	local passed, failed = 0, 0
	for _, name in selected do
		local ok, verdict = pcall(runOne, Motion, tokens, env, name)
		if not ok then
			env.emit(RunnerCore.PREFIX .. "|" .. name .. "|FAIL|" .. clean("problems=runner error: " .. tostring(verdict)))
			verdict = "FAIL"
		end
		if verdict == "PASS" then
			passed += 1
		else
			failed += 1
		end
		env.waitFrames(5)
	end
	env.emit(string.format("%s|_done|INFO|session=%s passed=%d failed=%d", RunnerCore.PREFIX, session, passed, failed))
	return passed, failed, session
end

RunnerCore._cases = CASE_FUNCS

return RunnerCore
