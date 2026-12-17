--!nonstrict
-- Adversarial tests beyond the spec's required list: re-entrancy, races,
-- bad numbers, handler failures, module copies.
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local CL = require("../src/CameraLease")
local Fake = require("./_fake")
local A = require("./_assert")

local T = {}

local function setup(opts)
	local engine = Fake.new(opts)
	CL._resetForTests(engine.adapter)
	return engine
end

T.acquire_during_released_callback = function()
	local engine = setup()
	local before = engine:read()
	local a = CL.acquire({ owner = "Intro", priority = 50, fov = 40 })
	a:setType("Scriptable")
	local b, bErr, seenInHandler
	a.Released:Connect(function(reason)
		-- the camera is already restored when Released fires
		seenInHandler = engine:read()
		b, bErr = CL.acquire({ owner = "Followup", priority = 10, fov = 33 })
	end)
	local changed = {}
	CL.Changed:Connect(function(info, reason)
		table.insert(changed, (info and info.owner or "nil") .. ":" .. reason)
	end)
	a:release()
	A.state(seenInHandler, before, "restored before Released handlers ran")
	A.eq(bErr, nil, "acquire inside Released succeeds")
	A.truthy(b:isActive(), "follow-up holds")
	A.eq(engine.camera.FieldOfView, 33, "follow-up fov")
	-- the outer, stale Changed(nil) is suppressed: the last Changed is the truth
	A.list(changed, { "Followup:acquired" }, "Changed sequence")
	A.eq(CL.current().owner, "Followup")
	-- the re-assert from A's restore was cancelled: it must not undo B's writes
	engine:step()
	A.eq(engine.camera.FieldOfView, 33, "B's fov survives the next frame")
	A.eq(engine:liveBindings(), 0, "no pending re-assert binding")
	-- B snapshotted the restored state, so B's end restores the original
	b:release()
	A.state(engine:read(), before, "original after the follow-up ends")
end

T.acquire_during_preempted_callback = function()
	local engine = setup()
	local before = engine:read()
	local a = CL.acquire({ owner = "Intro", priority = 50, fov = 40 })
	local tie, tieErr, a2, a2Err
	a.Released:Connect(function(reason)
		A.eq(reason, "preempted")
		tie, tieErr = CL.acquire({ owner = "Intro", priority = 50 }) -- same owner, but B holds now
		a2, a2Err = CL.acquire({ owner = "IntroAgain", priority = 100, fov = 20 })
	end)
	local b, bErr = CL.acquire({ owner = "Boss", priority = 80, fov = 30 })
	A.eq(tie, nil, "re-acquire at the old priority is busy")
	A.eq(tieErr, "busy")
	A.eq(a2Err, nil, "a higher priority inside the handler preempts B")
	-- acquire(B) returned a lease that a handler already ended
	A.eq(bErr, nil)
	A.falsy(b:isActive(), "B was preempted before acquire returned")
	A.eq(b.endReason, "preempted")
	A.eq(CL.current().owner, "IntroAgain")
	A.eq(engine.camera.FieldOfView, 20)
	A.eq(b:setFov(70), false, "B cannot write")
	a2:release()
	A.state(engine:read(), before, "still the first snapshot after nested preemption")
end

T.release_inside_released_handler = function()
	local engine = setup()
	local before = engine:read()
	local a = CL.acquire({ owner = "Intro", priority = 50 })
	local count, inner = 0, nil
	a.Released:Connect(function()
		count += 1
		inner = a:release("skipped")
	end)
	A.eq(a:release(), true)
	A.eq(count, 1, "Released fired once")
	A.eq(inner, false, "release inside the handler is a no-op")
	A.eq(a.endReason, "released", "first reason kept")
	A.state(engine:read(), before)
end

T.timeout_after_manual_release = function()
	-- the fake ignores timer cancels, so A's timer still fires later
	local engine = setup({ ignoreTimerCancel = true })
	local before = engine:read()
	local a = CL.acquire({ owner = "Intro", priority = 50, timeout = 1 })
	local reasons = {}
	a.Released:Connect(function(r)
		table.insert(reasons, r)
	end)
	engine:advance(0.5)
	a:release()
	engine:advance(0.1)
	local b = CL.acquire({ owner = "Next", priority = 10, fov = 44 })
	engine:advance(2) -- A's stale timer fires here
	A.list(reasons, { "released" }, "A ended once, as released")
	A.truthy(b:isActive(), "the stale timer did not end B")
	A.eq(engine.camera.FieldOfView, 44, "B untouched")
	b:release()
	A.state(engine:read(), before)
end

T.priority_ties = function()
	local engine = setup()
	local a = CL.acquire({ owner = "A", priority = 50 })
	local b, err = CL.acquire({ owner = "B", priority = 50 })
	A.eq(b, nil)
	A.eq(err, "busy", "tie: the holder keeps it")
	local c, errC = CL.acquire({ owner = "C", priority = 50.000001 })
	A.eq(errC, nil, "strictly higher preempts")
	A.eq(a.endReason, "preempted")
	c:release()
	local b2, errB2 = CL.acquire({ owner = "B", priority = 50 })
	A.eq(errB2, nil, "free again after release")
	A.truthy(b2:isActive())
	-- negative and zero priorities are fine numbers
	b2:release()
	local n = CL.acquire({ owner = "Neg", priority = -5 })
	local z, errZ = CL.acquire({ owner = "Zero", priority = 0 })
	A.eq(errZ, nil, "0 > -5 preempts")
	A.eq(n.endReason, "preempted")
	z:release()
	A.eq(engine.camera.FieldOfView, 70)
end

T.nan_negative_and_bad_options = function()
	local engine = setup()
	local nan = 0 / 0
	local cases = {
		{ "timeout NaN", { owner = "X", priority = 1, timeout = nan } },
		{ "timeout negative", { owner = "X", priority = 1, timeout = -1 } },
		{ "timeout zero", { owner = "X", priority = 1, timeout = 0 } },
		{ "timeout inf", { owner = "X", priority = 1, timeout = math.huge } },
		{ "timeout string", { owner = "X", priority = 1, timeout = "5" } },
		{ "priority NaN", { owner = "X", priority = nan } },
		{ "priority inf", { owner = "X", priority = math.huge } },
		{ "priority missing", { owner = "X" } },
		{ "owner empty", { owner = "", priority = 1 } },
		{ "owner missing", { priority = 1 } },
		{ "fov NaN", { owner = "X", priority = 1, fov = nan } },
		{ "fov zero", { owner = "X", priority = 1, fov = 0 } },
		{ "fov 500", { owner = "X", priority = 1, fov = 500 } },
		{ "unknown trigger", { owner = "X", priority = 1, releaseOn = { "jump" } } },
		{ "releaseOn not a table", { owner = "X", priority = 1, releaseOn = "respawn" } },
	}
	for _, c in cases do
		local lease, err, detail = CL.acquire(c[2])
		A.eq(lease, nil, c[1] .. ": no lease")
		A.eq(err, "invalid", c[1] .. ": err")
		A.truthy(type(detail) == "string" and #detail > 0, c[1] .. ": detail")
	end
	local lease, err = CL.acquire(nil)
	A.eq(lease, nil)
	A.eq(err, "invalid", "nil options")
	A.eq(#engine.camera.writeLog, 0, "no camera write from invalid acquires")
	A.eq(CL.current(), nil)
	A.eq(engine:liveTimers(), 0, "no timer scheduled")
	-- a NaN timeout attempted while something is held does not disturb it
	local ok = CL.acquire({ owner = "Holder", priority = 1, timeout = 0.25 })
	CL.acquire({ owner = "Y", priority = 9, timeout = nan })
	A.truthy(ok:isActive(), "holder unaffected by an invalid acquire")
	engine:advance(0.3)
	A.eq(ok.endReason, "timeout", "a fractional timeout works")
end

T.module_rerequire = function()
	local again = require("../src/CameraLease")
	A.eq(again, CL, "require returns the same singleton")
	local engine = setup()
	local a = again.acquire({ owner = "Intro", priority = 50 })
	A.eq(CL.current().owner, "Intro", "state shared through both references")
	a:release()
	-- A second COPY of the module (e.g. a cloned ModuleScript) is a separate
	-- singleton and does not coordinate. This is a documented limit (README).
	local copy = luau.load(fs.readFile("src/CameraLease.luau"), { debugName = "CameraLeaseCopy" })()
	A.truthy(copy ~= CL, "a loaded copy is a different table")
	copy._resetForTests(engine.adapter)
	local x = CL.acquire({ owner = "One", priority = 50 })
	local y, errY = copy.acquire({ owner = "Two", priority = 10 })
	A.eq(errY, nil, "LIMIT: the copy does not see the first module's holder")
	y:release()
	x:release()
	A.eq(engine.camera.FieldOfView, 70)
	copy._resetForTests(nil)
end

T.reset_and_destroy_while_held = function()
	local engine = setup()
	local before = engine:read()
	local a = CL.acquire({ owner = "Intro", priority = 50, timeout = 3, releaseOn = { "respawn" } })
	a:setType("Scriptable")
	local r
	a.Released:Connect(function(reason)
		r = reason
	end)
	CL.destroy()
	A.eq(r, "destroyed")
	A.state(engine:read(), before, "destroy restores")
	local l, err = CL.acquire({ owner = "Late", priority = 1 })
	A.eq(l, nil)
	A.eq(err, "destroyed", "acquire after destroy")
	A.eq(engine:liveConnections(), 0)
	-- _resetForTests while held ends the lease as destroyed, too
	engine = setup()
	local b = CL.acquire({ owner = "Intro", priority = 50 })
	local rb
	b.Released:Connect(function(reason)
		rb = reason
	end)
	CL._resetForTests(engine.adapter)
	A.eq(rb, "destroyed")
	A.eq(b:setFov(30), false, "handle from before the reset cannot write")
	A.eq(b:release(), false)
	A.eq(engine:liveBindings(), 0, "reset cancels the pending re-assert")
end

T.reassert_beats_same_frame_camera_script_write = function()
	local engine = setup()
	local before = engine:read()
	local armed = 0
	-- a simulated default camera script at RenderPriority.Camera that writes
	-- a stale FOV on the frames after the release
	engine:addHook(engine.CAMERA_PRIORITY, function()
		if armed > 0 then
			armed -= 1
			engine.camera.FieldOfView = 42
			engine.camera.CameraType = "Scriptable"
		end
	end)
	local a = CL.acquire({ owner = "Intro", priority = 50, fov = 42 })
	a:release()
	armed = 2
	engine:step()
	A.state(engine:read(), before, "re-assert after the camera script on frame 1")
	engine:step()
	-- documented: the re-assert lasts one frame only (spec rule 5)
	A.eq(engine.camera.FieldOfView, 42, "frame 2 is not re-asserted (one frame only, by spec)")
end

T.respawn_humanoid_arrives_late = function()
	local engine = setup()
	local a = CL.acquire({ owner = "Intro", priority = 50, releaseOn = { "respawn" } })
	local focus = Fake.newInstance("Part", "focus")
	a:setSubject(focus)
	local writesBefore = engine.camera.writes.CameraSubject or 0
	local h = engine:respawn(true) -- Humanoid appears after CharacterAdded
	-- review fix 4: no Humanoid yet -> CameraSubject is not written (never nil)
	A.eq(engine.camera.CameraSubject, focus, "subject left as it was, not set to nil")
	A.eq(engine.camera.writes.CameraSubject or 0, writesBefore, "no subject write without a Humanoid")
	engine:step()
	A.eq(engine.camera.CameraSubject, h, "re-assert picks up the late Humanoid")
end

T.live_snapshot_subject_is_kept = function()
	local engine = setup()
	local statue = Fake.newInstance("Part", "Statue")
	engine.camera.CameraSubject = statue
	local a = CL.acquire({ owner = "Intro", priority = 50, releaseOn = { "respawn" } })
	a:setSubject(engine.humanoid)
	engine:respawn()
	A.eq(engine.camera.CameraSubject, statue, "a live snapshot subject is restored, not replaced")
end

T.handler_errors_and_yields_do_not_break_release = function()
	local engine = setup()
	local before = engine:read()
	local a = CL.acquire({ owner = "Intro", priority = 50 })
	local afterYield, laterHandler = false, false
	a.Released:Connect(function()
		error("handler failure on purpose")
	end)
	a.Released:Connect(function()
		coroutine.yield()
		afterYield = true
	end)
	a.Released:Connect(function()
		laterHandler = true
	end)
	local changed = 0
	CL.Changed:Connect(function()
		changed += 1
	end)
	A.eq(a:release(), true, "release completes")
	A.truthy(laterHandler, "handlers after a failing/yielding one still run")
	A.falsy(afterYield, "a yielding handler is suspended, not awaited")
	A.eq(changed, 1, "Changed still fires")
	A.state(engine:read(), before)
	A.truthy(#engine.warnings >= 1 and string.find(engine.warnings[1], "on purpose", 1, true), "error reported via adapter.warn")
end

T.no_camera_and_bad_adapter = function()
	local engine = setup()
	engine.camera = nil
	local l, err = CL.acquire({ owner = "Intro", priority = 50 })
	A.eq(l, nil)
	A.eq(err, "no_camera")
	A.eq(CL.current(), nil)
	local ok = pcall(CL._resetForTests, { getCamera = function() end })
	A.falsy(ok, "an adapter missing functions is refused")
	CL._resetForTests(nil)
	local l2, err2 = CL.acquire({ owner = "Intro", priority = 50 })
	A.eq(l2, nil)
	A.eq(err2, "no_adapter", "outside Roblox with no adapter")
end

T.unknown_release_reason_still_releases = function()
	local engine = setup()
	local before = engine:read()
	local a = CL.acquire({ owner = "Intro", priority = 50 })
	a:setType("Scriptable")
	A.eq(a:release("timeout"), true, "still releases")
	A.eq(a.endReason, "released", "reserved reasons cannot be forged")
	A.state(engine:read(), before)
	A.truthy(#engine.warnings == 1, "warned once")
end

T.restore_write_failure_continues = function()
	local engine = setup()
	local before = engine:read()
	local a = CL.acquire({ owner = "Intro", priority = 50 })
	a:setType("Scriptable")
	a:setFov(30)
	-- the snapshot subject becomes something the camera refuses to accept
	local mt = getmetatable(engine.camera)
	local orig = mt.__newindex
	mt.__newindex = function(t, k, v)
		if k == "CameraSubject" then
			error("refused subject")
		end
		orig(t, k, v)
	end
	a:release()
	mt.__newindex = orig
	A.eq(engine.camera.CameraType, before.type, "type restored despite the subject failure")
	A.eq(engine.camera.FieldOfView, before.fov, "fov restored despite the subject failure")
	A.truthy(#engine.warnings >= 1, "failure reported")
end

T.many_cycles_no_growth = function()
	local engine = setup()
	local gui = engine:newGui()
	for i = 1, 2000 do
		local l = CL.acquire({ owner = "Loop" .. (i % 3), priority = i % 7, timeout = 1, releaseOn = { "respawn", "guiClosed" }, guiObject = gui })
		if l then
			if i % 5 == 0 then
				engine:advance(1.5)
			elseif i % 11 == 0 then
				engine:respawn()
			elseif i % 2 == 0 then
				l:release("skipped")
			end
		end
		engine:step()
	end
	local cur = CL.current()
	if cur then
		CL.destroy()
	end
	engine:step()
	A.eq(engine:liveConnections(), 0, "connections")
	A.eq(engine:liveTimers(), 0, "timers")
	A.eq(engine:liveBindings(), 0, "bindings")
	A.eq(CL._debugCounts().liveLeaseSignals, 0, "lease signals")
	A.eq(engine.camera.FieldOfView, 70)
	A.eq(engine.camera.CameraType, "Custom")
	A.eq(engine.camera.CameraSubject, engine.humanoid)
end

return T
