--!nonstrict
-- The runtime kit's case logic, run offline against the fake engine. This
-- proves the kit's checks pass on a correct module and FAIL (never silently
-- pass) on broken behaviour. It is not a substitute for the Play-mode run.
local CL = require("../src/CameraLease")
local Fake = require("./_fake")
local FakeEnv = require("./_fake_env")
local RunnerCore = require("../kit/RunnerCore")
local A = require("./_assert")

local T = {}

local function parse(line)
	local case, verdict, details = string.match(line, "^CLEASE|([%w_]+)|(%u+)|(.*)$")
	return case, verdict, details
end

local function byCase(lines)
	local out = {}
	for _, line in lines do
		local case, verdict, details = parse(line)
		A.truthy(case, "line format: " .. line)
		out[case] = { verdict = verdict, details = details }
	end
	return out
end

T.all_cases_pass_on_fake_engine = function()
	local engine = Fake.new()
	CL._resetForTests(engine.adapter)
	local env = FakeEnv.new(engine)
	local passed, failed = RunnerCore.run(CL, env, { session = "offline" })
	local cases = byCase(env.lines)
	for _, name in RunnerCore.CASES do
		A.truthy(cases[name], "line for " .. name)
		A.eq(cases[name].verdict, "PASS", name .. " (" .. tostring(cases[name].details) .. ")")
	end
	A.eq(passed, #RunnerCore.CASES)
	A.eq(failed, 0)
	A.eq(cases._start.verdict, "INFO")
	A.truthy(string.find(cases._start.details, "cases=" .. table.concat(RunnerCore.runOrder(), ","), 1, true), "start lists cases")
	A.truthy(string.find(cases._done.details, "passed=" .. #RunnerCore.CASES .. " failed=0", 1, true), "done line")
	A.eq(env.lines[1]:sub(1, 14), "CLEASE|_start|", "first line")
	A.eq(env.lines[#env.lines]:sub(1, 13), "CLEASE|_done|", "last line")
	A.eq(engine:liveConnections(), 0, "no leaked connections after the whole run")
end

T.camera_script_override_is_reported_as_fail = function()
	-- a camera script that keeps writing the FOV on every frame after the
	-- release (beyond the one-frame re-assert): the kit must report FAIL at
	-- f1/f10, not PASS. One fresh engine per case, because the sabotage
	-- leaves the camera changed for whatever runs next.
	for _, caseName in { "complete", "timeout", "gui_removed", "respawn" } do
		local engine = Fake.new()
		CL._resetForTests(engine.adapter)
		local env = FakeEnv.new(engine)
		local sabotage = false
		engine:addHook(engine.CAMERA_PRIORITY + 5, function()
			if sabotage then
				engine.camera.FieldOfView = 42
			end
		end)
		local wrapped = setmetatable({}, { __index = CL })
		wrapped.acquire = function(opts)
			local lease, err = CL.acquire(opts)
			if lease then
				lease.Released:Connect(function()
					sabotage = true
				end)
			end
			return lease, err
		end
		RunnerCore.run(wrapped, env, { cases = { caseName } })
		local cases = byCase(env.lines)
		A.eq(cases[caseName].verdict, "FAIL", caseName .. " must fail under sabotage")
		A.truthy(string.find(cases[caseName].details, "fov 42", 1, true), "details name the fov: " .. cases[caseName].details)
	end
end

T.broken_module_never_passes = function()
	-- a module that accepts everything and never restores or signals
	local engine = Fake.new()
	local env = FakeEnv.new(engine)
	local broken = {}
	function broken.acquire(opts)
		local lease = {
			owner = opts.owner,
			Released = { Connect = function() return { Disconnect = function() end } end },
		}
		function lease:setType(v) engine.camera.CameraType = v return true end
		function lease:setCFrame(v) engine.camera.CFrame = v return true end
		function lease:setFov(v) engine.camera.FieldOfView = v return true end
		function lease:setSubject(v) engine.camera.CameraSubject = v return true end
		function lease:release() return true end
		return lease, nil
	end
	function broken.current() return nil end
	function broken.destroy() end
	local passed, failed = RunnerCore.run(broken, env, { session = "broken" })
	A.eq(passed, 0, "no case passes with a broken module")
	A.eq(failed, #RunnerCore.CASES)
end

T.respawn_failure_is_reported = function()
	local engine = Fake.new()
	CL._resetForTests(engine.adapter)
	local env = FakeEnv.new(engine, { respawnFails = true })
	RunnerCore.run(CL, env, { cases = { "respawn", "complete" } })
	local cases = byCase(env.lines)
	A.eq(cases.respawn.verdict, "FAIL")
	A.truthy(string.find(cases.respawn.details, "respawn did not happen", 1, true), cases.respawn.details)
	-- the leftover lease is torn down so the run continues and reports honestly
	A.truthy(cases.complete, "later case still reported")
end

T.details_never_break_the_line_format = function()
	local engine = Fake.new()
	CL._resetForTests(engine.adapter)
	local env = FakeEnv.new(engine)
	local origDescribe = env.describe
	env.describe = function(v)
		return "a|b\nc " .. origDescribe(v)
	end
	RunnerCore.run(CL, env, { cases = { "complete" }, session = "x|y" })
	for _, line in env.lines do
		A.falsy(string.find(line, "\n", 1, true), "no newline in a line")
		local _, bars = string.gsub(line, "|", "")
		A.eq(bars, 3, "exactly three separators: " .. line)
	end
end

-- Review fix 1: a module whose setters report success but never write (and,
-- "inert", whose acquire also ignores fov) must FAIL every kit case.
local function fakeSuccessModule(mode: string)
	local w = setmetatable({}, { __index = CL })
	w.acquire = function(opts)
		if mode == "inert" and type(opts) == "table" then
			opts = table.clone(opts)
			opts.fov = nil
		end
		local lease, err, detail = CL.acquire(opts)
		if lease == nil then
			return nil, err, detail
		end
		local proxy = setmetatable({}, {
			__index = function(_, k)
				local v = lease[k]
				if type(v) == "function" then
					return function(_, ...)
						return v(lease, ...)
					end
				end
				return v
			end,
		})
		for _, m in { "setType", "setCFrame", "setFov", "setSubject" } do
			proxy[m] = function()
				return true
			end
		end
		return proxy, err
	end
	return w
end

for _, mode in { "nowrite", "inert" } do
	T["fix1_" .. mode .. "_module_fails_every_case"] = function()
		local engine = Fake.new()
		CL._resetForTests(engine.adapter)
		local env = FakeEnv.new(engine)
		local passed, failed = RunnerCore.run(fakeSuccessModule(mode), env, { session = mode })
		local cases = byCase(env.lines)
		for _, name in RunnerCore.CASES do
			A.eq(cases[name].verdict, "FAIL", mode .. ": " .. name .. " (" .. tostring(cases[name].details) .. ")")
			A.truthy(string.find(cases[name].details, "held", 1, true), mode .. ": " .. name .. " names a held check")
		end
		A.eq(passed, 0)
		A.eq(failed, #RunnerCore.CASES)
	end
end

T.fix1_correct_module_runs_held_checks_in_every_case = function()
	local engine = Fake.new()
	CL._resetForTests(engine.adapter)
	local env = FakeEnv.new(engine)
	RunnerCore.run(CL, env, {})
	for _, line in env.lines do
		local case, verdict, details = string.match(line, "^CLEASE|([%w_]+)|(%u+)|(.*)$")
		if case and case:sub(1, 1) ~= "_" then
			A.eq(verdict, "PASS", case)
			local n = tonumber(string.match(details, "held_checks=(%d+)"))
			A.truthy(n and n >= 1, case .. " ran held checks: " .. details)
		end
	end
end

return T
