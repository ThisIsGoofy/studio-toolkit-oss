--!nonstrict
-- The real-engine respawn defect (Studio 0.751, session e6286356, kit 0.2.0):
-- inside Released the CameraSubject was still the cutscene focus part because
-- the old Humanoid was gone and the new one had not arrived at CharacterAdded.
-- The fake engine models that order (Fake respawn humanoidDelayFrames, the
-- default camera scripts adopting the Humanoid a frame later), and these tests
-- pin the fix: restore targets the CURRENT local Humanoid before Released,
-- the respawn trigger waits (bounded) for it, and any restore that cannot be
-- finished synchronously says so in the release info.
local CL = require("../src/CameraLease")
local Fake = require("./_fake")
local FakeEnv = require("./_fake_env")
local RunnerCore = require("../kit/RunnerCore")
local A = require("./_assert")

local T = {}

local function measured()
	local engine = Fake.new({ defaultCameraAdopts = true })
	CL._resetForTests(engine.adapter)
	return engine
end

local function cutscene(engine, lease)
	local focus = Fake.newInstance("Part", "KitFocus")
	lease:setType("Scriptable")
	lease:setCFrame({ tag = "cut" })
	lease:setFov(37)
	lease:setSubject(focus)
	engine:step()
	return focus
end

local function watch(lease, engine)
	local w = { reasons = {} }
	lease.Released:Connect(function(reason, info)
		table.insert(w.reasons, reason)
		w.info = info
		w.sync = engine:read()
		w.humanoidAtSync = engine.humanoid
	end)
	return w
end

local function line(lines, case)
	for _, l in lines do
		local c, verdict, details = string.match(l, "^CLEASE|([%w_]+)|(%u+)|(.*)$")
		if c == case then
			return verdict, details
		end
	end
	return nil, nil
end

-- 1. The kit's own `respawn` case on the measured engine order: FAILed with
-- "sync: subject Part:KitFocus!=Humanoid:Humanoid2" before the fix.
T.kit_respawn_case_passes_with_late_humanoid = function()
	local engine = measured()
	local env = FakeEnv.new(engine, { humanoidDelayFrames = 1 })
	RunnerCore.run(CL, env, { cases = { "respawn" }, session = "measured" })
	local verdict, details = line(env.lines, "respawn")
	A.eq(verdict, "PASS", "respawn on the measured order (" .. tostring(details) .. ")")
end

T.kit_all_original_cases_pass_with_late_humanoid = function()
	local engine = measured()
	local env = FakeEnv.new(engine, { humanoidDelayFrames = 1 })
	local cases = table.move(RunnerCore.CASES, 1, RunnerCore.ORIGINAL_CASE_COUNT, 1, {})
	local passed, failed = RunnerCore.run(CL, env, { cases = cases, session = "measured" })
	A.eq(failed, 0, "failures: " .. table.concat(env.lines, "\n"))
	A.eq(passed, 11)
end

-- ---------------------------------------------------------------------------
-- kit 0.3.0: the new cases pass on the measured order and FAIL (never pass
-- silently) when the module or the fixture misbehaves
-- ---------------------------------------------------------------------------
local NEW_CASES = table.move(RunnerCore.CASES, RunnerCore.ORIGINAL_CASE_COUNT + 1, #RunnerCore.CASES, 1, {})

T.kit_v3_case_list = function()
	A.eq(RunnerCore.KIT_VERSION, "0.3.0")
	A.eq(RunnerCore.ORIGINAL_CASE_COUNT, 11)
	A.list(table.move(RunnerCore.CASES, 1, 11, 1, {}), { "complete", "skip", "preempt", "busy", "timeout",
		"double_acquire", "gui_disabled", "gui_removed", "respawn", "camera_replaced", "destroyed" }, "0.2.0 cases first, unchanged")
	A.list(NEW_CASES, { "queued_interrupt", "respawn_held_timeout", "respawn_twice", "timeout_during_respawn",
		"competing_writer", "preempt_during_respawn", "release_no_character" })
	local order = RunnerCore.runOrder()
	A.eq(order[#order], "destroyed", "destroyed runs last")
	A.eq(#order, #RunnerCore.CASES)
end

T.kit_all_cases_pass_on_measured_order = function()
	local engine = measured()
	local env = FakeEnv.new(engine, { humanoidDelayFrames = 1 })
	local passed, failed = RunnerCore.run(CL, env, { session = "measured" })
	A.eq(failed, 0, "failures: " .. table.concat(env.lines, "\n"))
	A.eq(passed, #RunnerCore.CASES)
	A.eq(engine:liveConnections(), 0, "no leaked connections")
	A.eq(engine:liveBindings(), 0, "no leaked render bindings")
	for _, case in { "timeout_during_respawn", "release_no_character" } do
		local _, details = line(env.lines, case)
		A.truthy(string.find(details, "restore=pending/pending", 1, true), case .. " reports pending: " .. details)
		A.truthy(string.find(details, "settled=done", 1, true), case .. " settled: " .. details)
	end
	local _, d = line(env.lines, "respawn")
	A.truthy(string.find(d, "restore=done/current_humanoid", 1, true), d)
end

-- a 0.2.0-era module: Released carries no info (and no RestoreSettled)
local function withoutInfo()
	local w = setmetatable({ RestoreSettled = false }, { __index = CL })
	w.acquire = function(opts)
		local lease, err, detail = CL.acquire(opts)
		if lease == nil then
			return nil, err, detail
		end
		local proxy = setmetatable({}, { __index = function(_, k)
			local v = lease[k]
			if type(v) == "function" then
				return function(_, ...)
					return v(lease, ...)
				end
			end
			return v
		end })
		proxy.Released = {
			Connect = function(_, fn)
				return lease.Released:Connect(function(reason)
					fn(reason)
				end)
			end,
		}
		return proxy, err
	end
	return w
end

T.kit_honest_cases_fail_without_release_info = function()
	local engine = measured()
	local env = FakeEnv.new(engine, { humanoidDelayFrames = 1 })
	RunnerCore.run(withoutInfo(), env, { cases = NEW_CASES })
	for _, case in NEW_CASES do
		local verdict, details = line(env.lines, case)
		if case ~= "competing_writer" then
			A.eq(verdict, "FAIL", case .. ": " .. tostring(details))
			A.truthy(string.find(details, "no release info", 1, true), case .. ": " .. details)
		end
	end
end

T.kit_lying_done_is_caught = function()
	local engine = measured()
	local env = FakeEnv.new(engine, { humanoidDelayFrames = 1 })
	local w = setmetatable({}, { __index = CL })
	w.acquire = function(opts)
		local lease, err, detail = CL.acquire(opts)
		if lease then
			-- a module that claims "done" whatever happened
			local real = lease.Released
			lease.Released = setmetatable({
				Connect = function(_, fn)
					return real:Connect(function(reason, info)
						local lie = table.clone(info)
						lie.restore = "done"
						fn(reason, lie)
					end)
				end,
			}, { __index = real })
		end
		return lease, err, detail
	end
	RunnerCore.run(w, env, { cases = { "timeout_during_respawn", "release_no_character" } })
	local v1, d1 = line(env.lines, "timeout_during_respawn")
	A.eq(v1, "FAIL", d1)
	A.truthy(string.find(d1, "(info says done)", 1, true) or string.find(d1, "no Humanoid at the release", 1, true), d1)
	local v2, d2 = line(env.lines, "release_no_character")
	A.eq(v2, "FAIL", d2)
	A.truthy(string.find(d2, "expected restore=pending", 1, true), d2)
end

T.kit_writer_case_catches_a_module_that_keeps_writing = function()
	local engine = measured()
	local env = FakeEnv.new(engine, { humanoidDelayFrames = 1 })
	local released = false
	engine:addHook(engine.CAMERA_PRIORITY + 3, function()
		if released then
			engine.camera.FieldOfView = 70 -- a module that re-asserts every frame, forever
		end
	end)
	local w = setmetatable({}, { __index = CL })
	w.acquire = function(opts)
		local lease, err = CL.acquire(opts)
		if lease then
			lease.Released:Connect(function()
				released = true
			end)
		end
		return lease, err
	end
	RunnerCore.run(w, env, { cases = { "competing_writer" } })
	local v, d = line(env.lines, "competing_writer")
	A.eq(v, "FAIL", d)
	A.truthy(string.find(d, "kept writing", 1, true), d)
end

T.kit_writer_case_passes_and_reports_what_it_saw = function()
	local engine = measured()
	local env = FakeEnv.new(engine, { humanoidDelayFrames = 1 })
	RunnerCore.run(CL, env, { cases = { "competing_writer" } })
	local v, d = line(env.lines, "competing_writer")
	A.eq(v, "PASS", d)
	A.truthy(string.find(d, "held_seen_fov=55", 1, true), d)
	A.truthy(string.find(d, "f1_seen_fov=55", 1, true), d)
	A.eq(engine.camera.FieldOfView, 70, "the kit's cleanup restored the camera")
end

T.kit_fixture_without_gap_is_a_fail_not_a_pass = function()
	local engine = measured()
	local env = FakeEnv.new(engine, { slowIgnored = true })
	RunnerCore.run(CL, env, { cases = { "timeout_during_respawn", "preempt_during_respawn" } })
	for _, case in { "timeout_during_respawn", "preempt_during_respawn" } do
		local v, d = line(env.lines, case)
		A.eq(v, "FAIL", case .. ": " .. tostring(d))
		A.truthy(string.find(d, "setup:", 1, true) and string.find(d, "gap=no", 1, true), d)
	end
end

T.kit_release_no_character_setup_failure = function()
	local engine = measured()
	local env = FakeEnv.new(engine, { clearFails = true })
	RunnerCore.run(CL, env, { cases = { "release_no_character" } })
	local v, d = line(env.lines, "release_no_character")
	A.eq(v, "FAIL", d)
	A.truthy(string.find(d, "setup: the character was not removed", 1, true), d)
end

T.kit_queued_case_needs_changed = function()
	local engine = measured()
	local env = FakeEnv.new(engine)
	local w = setmetatable({
		Changed = { Connect = function() return { Disconnect = function() end } end },
	}, { __index = CL })
	RunnerCore.run(w, env, { cases = { "queued_interrupt" } })
	local v, d = line(env.lines, "queued_interrupt")
	A.eq(v, "FAIL", d)
	A.truthy(string.find(d, "Changed(nil) fired 0 times", 1, true), d)
end

T.kit_nonce_on_every_line = function()
	local engine = measured()
	local env = FakeEnv.new(engine, { humanoidDelayFrames = 1 })
	local nonce = "0123456789abcdef0123456789abcdef"
	RunnerCore.run(CL, env, { cases = { "complete", "skip" }, nonce = nonce, runner = "CameraLeaseKitRunner" })
	A.eq(#env.lines, 4)
	for _, l in env.lines do
		A.truthy(string.find(l, "|nonce=" .. nonce .. " ", 1, true), "nonce first in details: " .. l)
	end
	A.truthy(string.find(env.lines[1], "runner=CameraLeaseKitRunner", 1, true), env.lines[1])
	local env2 = FakeEnv.new(engine)
	RunnerCore.run(CL, env2, { cases = { "complete" } })
	local n1 = string.match(env2.lines[1], "nonce=(%x+)")
	A.eq(#n1, 32, "generated nonce is 32 hex digits")
	A.falsy(n1 == nonce)
end

-- 2. Library level: the respawn trigger waits for the new Humanoid, then
-- restores and fires Released with the new Humanoid already the subject.
T.respawn_trigger_waits_for_new_humanoid = function()
	local engine = measured()
	local original = engine:read()
	local lease = CL.acquire({ owner = "Intro", priority = 50, releaseOn = { "respawn" }, fov = 50 })
	local w = watch(lease, engine)
	cutscene(engine, lease)
	engine:respawn({ humanoidDelayFrames = 1 })
	A.eq(#w.reasons, 0, "not ended at CharacterAdded while the Humanoid is missing")
	A.truthy(lease:isActive(), "still the holder during the bounded wait")
	A.eq(engine.camera.CameraType, "Scriptable", "camera untouched during the wait")
	engine:advance(1 / 60)
	engine:step() -- the Humanoid replicates, then the wait's render step ends the lease
	A.list(w.reasons, { "respawn" })
	A.eq(w.sync.subject, engine.humanoid, "Released sees the NEW Humanoid")
	A.eq(w.sync.type, original.type)
	A.eq(w.sync.fov, original.fov)
	A.eq(w.info.restore, "done")
	A.eq(w.info.subject, "current_humanoid")
	A.truthy(w.info.respawnWait > 0, "the wait is reported: " .. tostring(w.info.respawnWait))
	A.eq(w.info.respawnWaitExpired, false)
	A.eq(lease.releaseInfo, w.info, "lease.releaseInfo")
	for _ = 1, 10 do
		engine:advance(1 / 60)
		engine:step()
	end
	A.eq(engine.camera.CameraSubject, engine.humanoid)
	A.eq(engine:liveConnections(), 0)
	A.eq(engine:liveBindings(), 0)
	A.eq(CL._debugCounts().restorePending, false)
end

T.respawn_with_humanoid_present_ends_synchronously = function()
	local engine = measured()
	local lease = CL.acquire({ owner = "Intro", priority = 50, releaseOn = { "respawn" } })
	local w = watch(lease, engine)
	cutscene(engine, lease)
	engine:respawn()
	A.list(w.reasons, { "respawn" }, "ended inside CharacterAdded")
	A.eq(w.sync.subject, engine.humanoid)
	A.eq(w.info.restore, "done")
	A.eq(w.info.respawnWait, 0)
end

-- The old character can still be in the DataModel at CharacterAdded: the
-- snapshot's subject was the LOCAL Humanoid, so the current one is restored,
-- never the stale one.
T.old_humanoid_still_alive_is_not_restored = function()
	local engine = measured()
	local oldHumanoid = engine.humanoid
	local lease = CL.acquire({ owner = "Intro", priority = 50, releaseOn = { "respawn" } })
	local w = watch(lease, engine)
	cutscene(engine, lease)
	engine:respawn({ keepOldAlive = true })
	A.truthy(oldHumanoid._alive, "old Humanoid still alive in this order")
	A.list(w.reasons, { "respawn" })
	A.eq(w.sync.subject, engine.humanoid, "current Humanoid, not the stale one")
	A.eq(w.info.subject, "current_humanoid")
	oldHumanoid:Destroy()
end

T.respawn_wait_is_bounded_and_reported = function()
	local engine = measured()
	local lease = CL.acquire({ owner = "Intro", priority = 50, releaseOn = { "respawn" } })
	local w = watch(lease, engine)
	cutscene(engine, lease)
	engine:respawn({ humanoidDelaySeconds = CL.respawnHumanoidWait + 1 })
	local frames = 0
	while #w.reasons == 0 and frames < 600 do
		engine:advance(1 / 60)
		engine:step()
		frames += 1
	end
	A.list(w.reasons, { "respawn" })
	A.truthy(engine.clock <= CL.respawnHumanoidWait + 0.1, "ended within the bound: " .. engine.clock)
	A.eq(w.info.respawnWaitExpired, true)
	A.eq(w.info.restore, "pending", "the subject is NOT claimed restored")
	A.eq(w.info.subject, "pending")
	A.eq(w.sync.type, "Custom", "type restored at once")
	A.eq(w.sync.fov, 70, "fov restored at once")
	local settled
	CL.RestoreSettled:Connect(function(result)
		settled = result
	end)
	for _ = 1, 120 do
		engine:advance(1 / 60)
		engine:step()
	end
	A.truthy(settled and settled.complete, "settled once the Humanoid appeared")
	A.eq(engine.camera.CameraSubject, engine.humanoid)
end

-- 3. Timeout while the new Humanoid is missing: Released fires on time and
-- reports the subject as pending; the job finishes it when the Humanoid lands.
T.timeout_during_respawn_gap_reports_pending = function()
	local engine = measured()
	local lease = CL.acquire({ owner = "Intro", priority = 50, timeout = 1 })
	local w = watch(lease, engine)
	local focus = cutscene(engine, lease)
	engine:respawn({ humanoidDelaySeconds = 2 })
	local settled
	CL.RestoreSettled:Connect(function(result)
		settled = result
	end)
	engine:advance(1.01)
	A.list(w.reasons, { "timeout" })
	A.eq(w.info.restore, "pending")
	A.eq(w.info.subject, "pending")
	A.eq(w.humanoidAtSync, nil)
	A.eq(w.sync.type, "Custom")
	A.eq(w.sync.fov, 70)
	A.eq(w.sync.subject, focus, "subject untouched while pending (never set to nil)")
	A.eq(settled, nil)
	for _ = 1, 90 do
		engine:advance(1 / 60)
		engine:step()
	end
	A.truthy(settled and settled.complete, "settled")
	A.eq(settled.subject, "current_humanoid")
	A.eq(engine.camera.CameraSubject, engine.humanoid)
	A.eq(CL._debugCounts().restorePending, false)
end

T.release_while_character_nil_then_respawn = function()
	local engine = measured()
	local lease = CL.acquire({ owner = "Intro", priority = 50 })
	local w = watch(lease, engine)
	cutscene(engine, lease)
	engine:clearCharacter()
	lease:release()
	A.eq(w.info.restore, "pending")
	A.eq(w.sync.type, "Custom")
	engine:step()
	engine:advance(0.5)
	engine:respawn()
	engine:step()
	A.eq(engine.camera.CameraSubject, engine.humanoid, "restored to the new Humanoid")
	A.eq(CL._debugCounts().restorePending, false)
end

-- 4. Preempt during the respawn wait: the waiting lease is preempted (no
-- respawn end later); the new holder's release restores the new Humanoid.
T.preempt_during_respawn_wait = function()
	local engine = measured()
	local a = CL.acquire({ owner = "Intro", priority = 50, releaseOn = { "respawn" } })
	local wa = watch(a, engine)
	cutscene(engine, a)
	engine:respawn({ humanoidDelaySeconds = 1 })
	A.eq(#wa.reasons, 0)
	local b = CL.acquire({ owner = "Boss", priority = 80 })
	A.truthy(b, "preempts during the wait")
	A.list(wa.reasons, { "preempted" })
	A.eq(wa.info.restore, "carried_over")
	local wb = watch(b, engine)
	for _ = 1, 90 do
		engine:advance(1 / 60)
		engine:step()
	end
	A.list(wa.reasons, { "preempted" }, "no late respawn end")
	A.truthy(b:isActive())
	b:release()
	A.eq(wb.sync.subject, engine.humanoid)
	A.eq(wb.info.restore, "done")
	A.eq(engine:liveBindings(), 1, "only the one-frame re-assert")
	engine:step()
	A.eq(engine:liveBindings(), 0)
end

-- 5. Two respawns back to back while the lease waits: the newest Humanoid wins.
T.respawn_twice_during_wait = function()
	local engine = measured()
	local lease = CL.acquire({ owner = "Intro", priority = 50, releaseOn = { "respawn" } })
	local w = watch(lease, engine)
	cutscene(engine, lease)
	engine:respawn({ humanoidDelayFrames = 2 })
	local second = engine:respawn({ humanoidDelayFrames = 2 })
	for _ = 1, 4 do
		engine:advance(1 / 60)
		engine:step()
	end
	A.list(w.reasons, { "respawn" }, "ended once")
	A.eq(w.sync.subject, second)
	A.eq(engine.camera.CameraSubject, second)
end

-- After the release, a second respawn before the re-assert frame: the
-- re-assert writes the newest Humanoid, never the one that just died.
T.respawn_after_release_reassert_targets_newest = function()
	local engine = measured()
	local lease = CL.acquire({ owner = "Intro", priority = 50, releaseOn = { "respawn" } })
	cutscene(engine, lease)
	engine:respawn()
	A.falsy(lease:isActive())
	local newest = engine:respawn({ humanoidDelayFrames = 1 })
	for _ = 1, 3 do
		engine:advance(1 / 60)
		engine:step()
	end
	A.eq(engine.camera.CameraSubject, newest)
end

-- A subject that is not the local Humanoid is restored as it was (no wait).
T.non_character_subject_is_restored_unchanged = function()
	local engine = measured()
	local part = Fake.newInstance("Part", "Statue")
	engine.camera.CameraSubject = part
	local lease = CL.acquire({ owner = "Intro", priority = 50, releaseOn = { "respawn" } })
	local w = watch(lease, engine)
	cutscene(engine, lease)
	engine:respawn({ humanoidDelayFrames = 3 })
	A.list(w.reasons, { "respawn" }, "no wait: the subject does not depend on the character")
	A.eq(w.sync.subject, part)
	A.eq(w.info.subject, "snapshot")
	A.eq(w.info.restore, "done")
end

-- A Released handler that yields does not hold up the release or Changed.
T.yielding_handler_does_not_block_deferred_respawn = function()
	local engine = measured()
	local lease = CL.acquire({ owner = "Intro", priority = 50, releaseOn = { "respawn" } })
	local resumed = false
	lease.Released:Connect(function()
		coroutine.yield()
		resumed = true
	end)
	local changed = {}
	CL.Changed:Connect(function(info, reason)
		table.insert(changed, reason)
	end)
	cutscene(engine, lease)
	engine:respawn({ humanoidDelayFrames = 1 })
	engine:advance(1 / 60)
	engine:step()
	A.list(changed, { "respawn" })
	A.eq(CL.current(), nil)
	A.falsy(resumed)
end

-- Known limitation (documented): the CFrame is snapshotted only when the
-- camera started as Scriptable; from Custom it is left to the camera scripts.
T.cframe_only_restored_from_scriptable = function()
	local engine = measured()
	local before = engine.camera.CFrame
	local lease = CL.acquire({ owner = "Intro", priority = 50 })
	cutscene(engine, lease)
	lease:release()
	A.eq(engine.camera.CFrame.tag, "cut", "from Custom: CFrame not restored by the lease")
	A.falsy(engine.camera.CFrame == before)
	engine:step() -- the restore job finishes (a pending job would carry its own snapshot)
	engine.camera.CameraType = "Scriptable"
	engine.camera.CFrame = { tag = "start" }
	local start = engine.camera.CFrame
	local l2 = CL.acquire({ owner = "Intro", priority = 50 })
	cutscene(engine, l2)
	l2:release()
	A.eq(engine.camera.CFrame, start, "from Scriptable: CFrame restored")
end

-- A preempted lease's info says the snapshot carried over (nothing restored).
T.release_info_on_every_end_path = function()
	local engine = measured()
	local seen = {}
	local function track(lease)
		lease.Released:Connect(function(reason, info)
			seen[reason] = info
		end)
	end
	local a = CL.acquire({ owner = "A", priority = 10 })
	track(a)
	local b = CL.acquire({ owner = "B", priority = 20, timeout = 1 })
	track(b)
	engine:advance(1.5)
	A.eq(seen.preempted.restore, "carried_over")
	A.eq(seen.timeout.restore, "done")
	A.eq(seen.timeout.subject, "snapshot")
	local c = CL.acquire({ owner = "C", priority = 1 })
	track(c)
	c:release("skipped")
	A.eq(seen.skipped.restore, "done")
	local d = CL.acquire({ owner = "D", priority = 1 })
	track(d)
	CL.destroy()
	A.eq(seen.destroyed.restore, "done")
end

return T
