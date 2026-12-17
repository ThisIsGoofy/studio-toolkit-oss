--!nonstrict
-- The kit's RunnerCore against a simulated engine switched to each answer the
-- Studio run might give: the verdicts and the reported values must follow.
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local A = require("./_assert")
local Fakes = require("./test_kit_fakes")
local Motion = require("../src/Motion")
local RunnerCore = require("../kit/RunnerCore")

local function tokens()
	return luau.load(fs.readFile("kit/MotionTokens.luau"), { debugName = "MotionTokens" })()
end

local function run(opts, cases)
	local env, engine = Fakes.env(opts)
	local passed, failed, session = RunnerCore.run(Motion, tokens(), env, { session = "s1", cases = cases })
	return passed, failed, Fakes.byCase(engine.lines), engine, session
end

local function has(s: string?, needle: string, msg: string?)
	A.truthy(s ~= nil and string.find(s, needle, 1, true) ~= nil, (msg or "contains") .. ": '" .. needle .. "' in " .. tostring(s))
end

local function lacks(s: string?, needle: string, msg: string?)
	A.truthy(s == nil or string.find(s, needle, 1, true) == nil, (msg or "lacks") .. ": '" .. needle .. "' in " .. tostring(s))
end

local T = {}

T.all_pass_when_engine_matches_the_assumptions = function()
	local passed, failed, rows, engine = run({})
	A.eq(failed, 0, "failed (" .. table.concat(engine.lines, "\n") .. ")")
	A.eq(passed, #RunnerCore.CASES, "passed")
	for _, c in RunnerCore.CASES do
		A.eq(rows[c] and rows[c].verdict, "PASS", c)
	end
	has(rows.tween_conflict.details, "step_state=Cancelled")
	has(rows.tween_conflict.details, "reason=interrupted")
	has(rows.tween_conflict.details, "final=0,120,0,60")
	has(rows.delayed_start_value.info[1], "observed=delay_end")
	has(rows.delayed_start_value.details, "observed=delay_end")
	has(rows.two_motion_instances.details, "first_reason=interrupted")
	has(rows.two_motion_instances.details, "second_reason=completed")
	has(rows.completion.details, "Size=0.25,10,0,37")
	has(rows.completion.details, "BackgroundTransparency=0.25")
	has(rows.completion.details, "BackgroundColor3=0.25,0.5,0.75")
	has(rows.chain_completion.details, "final=0,200,0,100")
	has(rows.chain_completion.details, "min_x=196")
	has(rows.tween_conflict_chain.details, "reason=interrupted")
	-- every case's frame was disposed
	A.eq(engine.disposed, #RunnerCore.CASES, "frames disposed")
end

T.session_header_and_done_lines = function()
	local _, _, _, engine = run({ engineVersion = "0.751.0 x" })
	local first, last = engine.lines[1], engine.lines[#engine.lines]
	A.eq(first, "MSKIT|_start|INFO|session=s1 kit=" .. RunnerCore.KIT_VERSION .. " motion=" .. Motion.VERSION .. " engine=0.751.0_x cases=" .. table.concat(RunnerCore.CASES, ","))
	A.eq(last, "MSKIT|_done|INFO|session=s1 passed=6 failed=0")
	for _, line in engine.lines do
		A.truthy(string.match(line, "^MSKIT|[%w_]+|[A-Z]+|[^|\r\n]*$"), "one field-safe line: " .. line)
	end
end

T.delayed_start_read_at_play_fails_and_reports_it = function()
	local _, failed, rows = run({ startValue = "play" }, { "delayed_start_value", "chain_completion" })
	A.eq(failed, 1, "only the delayed case fails")
	A.eq(rows.delayed_start_value.verdict, "FAIL")
	has(rows.delayed_start_value.info[1], "observed=play")
	has(rows.delayed_start_value.details, "observed=play")
	has(rows.delayed_start_value.details, "problems=observed=play")
	-- button.press still ends on its rest size (the goals are resolved at play)
	A.eq(rows.chain_completion.verdict, "PASS")
end

-- If the engine starts a chained step before it finishes the previous one on
-- the same frame, the conflict rule cancels the previous step and an
-- untouched button.press ends `interrupted`: chain_completion must say so.
-- (Motion's old way, every step played at once with DelayTime, in the
-- conflict-at-start order: the scenario this kit test was written for. With
-- a scheduler Motion no longer depends on the in-frame order: see
-- chain_cases_pass_in_the_measured_engine_order.)
T.chained_step_starting_first_is_reported = function()
	local _, _, rows = run({ startFirst = true, conflictAt = "start", noSchedule = true }, { "chain_completion" })
	A.eq(rows.chain_completion.verdict, "FAIL")
	has(rows.chain_completion.details, "reason=interrupted")
	has(rows.chain_completion.details, "step 1 tween is Cancelled")
	has(rows.chain_completion.details, "final=0,200,0,100")
end

-- The engine order measured in Studio 0.751 (session d784fb8e) is the fake's
-- default: a DELAYED tween cancels a running tween on the same property when
-- it is Played. Played all at once with DelayTime, button.press lost its
-- press (Size 200 on every frame) and ended `interrupted`. Motion now starts
-- a later step on the same property when its time comes (adapter.schedule),
-- so both chain cases pass in that order, whichever runs first in a frame.
T.chain_cases_pass_in_the_measured_engine_order = function()
	for _, o in { {}, { timers = "last" }, { startFirst = true }, { startFirst = true, timers = "last" }, { deferEvents = false }, { deferEvents = false, timers = "last", startFirst = true } } do
		local label = "timers=" .. tostring(o.timers or "first") .. " startFirst=" .. tostring(o.startFirst == true) .. " deferEvents=" .. tostring(o.deferEvents ~= false)
		local _, failed, rows, engine = run(o, { "chain_completion", "tween_conflict_chain" })
		A.eq(failed, 0, label .. " (" .. table.concat(engine.lines, "\n") .. ")")
		A.eq(rows.chain_completion.verdict, "PASS", label)
		has(rows.chain_completion.details, "reason=completed", label)
		has(rows.chain_completion.details, "min_x=196", label)
		has(rows.chain_completion.details, "max_x=200", label)
		has(rows.chain_completion.details, "final=0,200,0,100", label)
		A.eq(rows.tween_conflict_chain.verdict, "PASS", label)
		has(rows.tween_conflict_chain.details, "reason=interrupted", label)
		has(rows.tween_conflict_chain.details, "step1_state=Cancelled", label)
		-- step 2 was not played yet when the plain tween started
		has(rows.tween_conflict_chain.details, "step2_state_at_plain=Begin", label)
		A.truthy(engine.scheduled >= 2, label .. ": step 2 went through the adapter's scheduler")
	end
end

-- Without a scheduler in the adapter Motion keeps the old way (every step
-- played at once, DelayTime): in the measured order that is exactly the
-- Studio failure, and the kit reports it the way Studio did.
T.adapter_without_scheduler_reproduces_the_studio_failure = function()
	local _, _, rows = run({ noSchedule = true }, { "chain_completion", "tween_conflict_chain" })
	A.eq(rows.chain_completion.verdict, "FAIL")
	has(rows.chain_completion.details, "reason=interrupted")
	has(rows.chain_completion.details, "min_x=200")
	has(rows.chain_completion.details, "max_x=200")
	has(rows.chain_completion.details, "step 1 tween is Cancelled, expected Completed")
	A.eq(rows.tween_conflict_chain.verdict, "FAIL")
	has(rows.tween_conflict_chain.details, "timing: step 1 had ended (Cancelled)")
end

-- The order the offline tests assumed before the Studio run (conflict when a
-- delayed tween starts) still passes every case.
T.all_pass_in_the_previously_assumed_order = function()
	local passed, failed, rows, engine = run({ conflictAt = "start" })
	A.eq(failed, 0, "failed (" .. table.concat(engine.lines, "\n") .. ")")
	A.eq(passed, #RunnerCore.CASES)
	has(rows.chain_completion.details, "min_x=196")
	local _, _, rows2 = run({ conflictAt = "start", noSchedule = true }, { "chain_completion" })
	A.eq(rows2.chain_completion.verdict, "PASS", "the old way passed in the assumed order: why the offline tests missed it")
end

T.no_conflict_rule_fails_conflict_cases = function()
	local _, _, rows = run({ conflict = false }, { "tween_conflict", "two_motion_instances", "completion" })
	A.eq(rows.tween_conflict.verdict, "FAIL")
	has(rows.tween_conflict.details, "expected Cancelled")
	A.eq(rows.two_motion_instances.verdict, "FAIL")
	has(rows.two_motion_instances.details, "first handle finished completed, expected interrupted")
	A.eq(rows.completion.verdict, "PASS")
end

T.conflict_without_completed_event_is_reported = function()
	local _, _, rows = run({ eventOnConflict = false }, { "tween_conflict" })
	A.eq(rows.tween_conflict.verdict, "FAIL")
	has(rows.tween_conflict.details, "step_state=Cancelled")
	has(rows.tween_conflict.details, "step_event=none")
	has(rows.tween_conflict.details, "handle:finished did not fire")
end

T.conflict_chain_reports_who_owns_the_final_value = function()
	local _, _, rows = run({}, { "tween_conflict_chain" })
	A.eq(rows.tween_conflict_chain.verdict, "PASS")
	-- the delayed step 2 starts after the plain tween and takes the property back
	has(rows.tween_conflict_chain.details, "final_owner=motion_step2")
	has(rows.tween_conflict_chain.details, "plain_event=Cancelled")
	-- an engine whose plain tween also cancels a DELAYED step 2: only Motion's
	-- old way (no scheduler: step 2 delayed from play(); conflict at start)
	-- has a delayed step 2 for it to cancel
	local _, _, rows2 = run({ conflictDelayed = true, conflictAt = "start", noSchedule = true }, { "tween_conflict_chain" })
	A.eq(rows2.tween_conflict_chain.verdict, "PASS")
	has(rows2.tween_conflict_chain.details, "final_owner=plain")
	has(rows2.tween_conflict_chain.details, "step2_state=Cancelled")
	-- with the scheduler step 2 is not played (so not delayed) when the plain
	-- tween starts: it starts on time and takes the property back
	local _, _, rows3 = run({ conflictDelayed = true }, { "tween_conflict_chain" })
	A.eq(rows3.tween_conflict_chain.verdict, "PASS")
	has(rows3.tween_conflict_chain.details, "step2_state_at_plain=Begin")
	has(rows3.tween_conflict_chain.details, "final_owner=motion_step2")
	has(rows3.tween_conflict_chain.details, "plain_event=Cancelled")
end

T.late_waits_fail_on_timing_not_on_the_engine = function()
	local _, _, rows = run({ waitLag = 0.5 }, { "tween_conflict", "delayed_start_value", "two_motion_instances", "tween_conflict_chain" })
	for _, c in { "tween_conflict", "delayed_start_value", "two_motion_instances", "tween_conflict_chain" } do
		A.eq(rows[c].verdict, "FAIL", c)
		has(rows[c].details, "timing:", c)
	end
end

T.case_filter_and_unknown_case = function()
	local passed, failed, rows, engine = run({}, { "completion" })
	A.eq(passed + failed, 1)
	A.truthy(rows.completion and rows.tween_conflict == nil, "only the selected case")
	has(engine.lines[1], "cases=completion")
	A.raises(function()
		run({}, { "nope" })
	end, "unknown case 'nope'")
end

T.case_error_becomes_a_fail_line_and_the_run_continues = function()
	local env, engine = Fakes.env({})
	local realNew = env.newFrame
	local calls = 0
	env.newFrame = function(name, props)
		calls += 1
		if calls == 1 then
			error("boom | with a bar\nand a newline")
		end
		return realNew(name, props)
	end
	local passed, failed = RunnerCore.run(Motion, tokens(), env, { session = "s2", cases = { "tween_conflict", "completion" } })
	A.eq(failed, 1)
	A.eq(passed, 1)
	local rows = Fakes.byCase(engine.lines)
	A.eq(rows.tween_conflict.verdict, "FAIL")
	has(rows.tween_conflict.details, "problems=error:")
	lacks(rows.tween_conflict.details, "\n")
	A.eq(rows.completion.verdict, "PASS")
end

T.wrong_end_value_fails_completion = function()
	local env, engine = Fakes.env({})
	local realPlain = env.adapter.create
	-- an engine that lands 1 px short
	env.adapter = {
		create = function(inst, f, goals)
			local g = {}
			for k, v in goals do
				if typeof(v) == "UDim2" then
					g[k] = env.udim2(v.X.Scale, v.X.Offset - 1, v.Y.Scale, v.Y.Offset)
				else
					g[k] = v
				end
			end
			return realPlain(inst, f, g)
		end,
	}
	RunnerCore.run(Motion, tokens(), env, { session = "s3", cases = { "completion" } })
	local rows = Fakes.byCase(engine.lines)
	A.eq(rows.completion.verdict, "FAIL")
	has(rows.completion.details, "Size ended 0.25,9,0,37, spec 0.25,10,0,37")
end

T.kit_tokens_match_their_spec_and_example = function()
	local tk = tokens()
	A.eq(tk.schema, Motion.TOKENS_SCHEMA)
	for _, name in { "button.press", "kit.grow", "kit.shrink", "kit.complete" } do
		A.truthy(tk.motions[name], name)
	end
	-- button.press is the example's motion, unchanged
	local press = tk.motions["button.press"].steps
	A.eq(#press, 2)
	A.list(press[1].to, { 0, -4, 0, -4 })
	A.eq(press[1].by, true)
	A.eq(press[1].duration, 0.08)
	A.eq(press[2].delay, 0.08)
	A.eq(press[2].style, "Back")
	-- and the spec's button.press (steps and the tokens they name) equals the example's
	local serde = require("@lune/serde")
	local kitSpec = serde.decode("json", fs.readFile("kit/kit.motion.json"))
	local example = serde.decode("json", fs.readFile("../../python/motion-specs/examples/studio-ui.motion.json"))
	local function deepEq(a, b): boolean
		if type(a) ~= "table" or type(b) ~= "table" then
			return a == b
		end
		for k, v in a do
			if not deepEq(v, b[k]) then
				return false
			end
		end
		for k in b do
			if a[k] == nil then
				return false
			end
		end
		return true
	end
	A.truthy(deepEq(kitSpec.motions["button.press"], example.motions["button.press"]), "button.press spec equals the example's")
	for _, tok in { "duration.instant", "duration.fast", "duration.press", "ease.out", "ease.emphasis", "size.press.shrink", "size.press.restore" } do
		A.truthy(kitSpec.tokens[tok] ~= nil and deepEq(kitSpec.tokens[tok], example.tokens[tok]), "token " .. tok .. " equals the example's")
	end
	A.eq(RunnerCore.KIT_VERSION, string.match(fs.readFile("kit/build_place.luau"), 'KIT_VERSION = "([^"]+)"'), "builder and core agree on the kit version")
end

return T
