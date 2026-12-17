--!nonstrict
-- Regression tests for the independent review (an internal stream report, not published,
-- "Review fixes"): pending restore without a camera, atomic acquire, late Humanoid.
local CL = require("../src/CameraLease")
local Fake = require("./_fake")
local A = require("./_assert")

local T = {}

local function setup(opts)
	local engine = Fake.new(opts)
	CL._resetForTests(engine.adapter)
	return engine
end

-- Fix 2, case A: camera nil at release; the SAME camera comes back (still in
-- the cutscene state) and another lease is taken before the next render step.
-- The new lease must snapshot the pending original, not the cutscene state.
T.fix2_nil_camera_then_acquire_uses_pending_snapshot = function()
	local engine = setup()
	engine.camera.FieldOfView = 55
	local a = CL.acquire({ owner = "Intro", priority = 50 })
	a:setType("Scriptable")
	a:setFov(30)
	local cam = engine.camera
	engine.camera = nil
	A.eq(a:release(), true)
	A.truthy(CL._debugCounts().restorePending, "restore still pending without a camera")
	engine.camera = cam -- back, still Scriptable / 30
	local b, err = CL.acquire({ owner = "Tip", priority = 10 })
	A.eq(err, nil)
	A.falsy(CL._debugCounts().restorePending, "the acquire took over the pending restore")
	b:release()
	engine:step()
	engine:step()
	A.eq(cam.FieldOfView, 55, "original fov")
	A.eq(cam.CameraType, "Custom", "original type")
	A.eq(engine:liveBindings(), 0, "no binding left")
end

-- Fix 2, case B: the camera is still nil on the next render step; it comes
-- back a frame later and must still get the restore.
T.fix2_camera_back_after_a_frame_is_restored = function()
	local engine = setup()
	engine.camera.FieldOfView = 55
	local before = engine:read()
	local c = CL.acquire({ owner = "Intro", priority = 50 })
	c:setType("Scriptable")
	c:setFov(30)
	local cam = engine.camera
	engine.camera = nil
	c:release()
	engine:step() -- no camera: keep trying
	A.truthy(CL._debugCounts().restorePending, "still pending")
	engine.camera = cam
	engine:step() -- applied
	A.eq(cam.FieldOfView, 55)
	A.eq(cam.CameraType, "Custom")
	engine:step() -- the one-frame re-assert
	A.state(engine:read(), before, "restored")
	A.falsy(CL._debugCounts().restorePending, "job finished")
	A.eq(engine:liveBindings(), 0)
	A.eq(CL.current(), nil)
end

T.fix2_restore_gives_up_at_deadline_with_warning = function()
	local engine = setup()
	local c = CL.acquire({ owner = "Intro", priority = 50 })
	c:setFov(30)
	engine.camera = nil
	c:release()
	for _ = 1, 10 do
		engine:step()
	end
	A.truthy(CL._debugCounts().restorePending, "retrying while within the deadline")
	engine:advance(CL.restoreDeadline + 0.1)
	engine:step()
	A.falsy(CL._debugCounts().restorePending, "gave up after the deadline")
	A.eq(engine:liveBindings(), 0, "no binding left")
	local found = false
	for _, w in engine.warnings do
		if string.find(w, "gave up", 1, true) and string.find(w, "no camera", 1, true) then
			found = true
		end
	end
	A.truthy(found, "warning names the missing camera")
end

T.fix2_reassert_still_one_frame_when_camera_present = function()
	local engine = setup()
	local a = CL.acquire({ owner = "Intro", priority = 50 })
	a:setFov(30)
	a:release()
	A.truthy(CL._debugCounts().restorePending, "pending until the re-assert frame")
	engine:step()
	A.falsy(CL._debugCounts().restorePending, "done after one frame")
	A.eq(engine:liveBindings(), 0)
end

-- Fix 3: an adapter error inside acquire leaves no holder and the previous
-- holder untouched.
T.fix3_acquire_is_atomic_on_adapter_error = function()
	local engine = setup()
	local a = CL.acquire({ owner = "Intro", priority = 50 })
	local aReasons = {}
	a.Released:Connect(function(r)
		table.insert(aReasons, r)
	end)
	a:setFov(30)
	local baseConns = engine:liveConnections()
	local origRespawn = engine.adapter.connectRespawn
	engine.adapter.connectRespawn = function()
		error("adapter failure on purpose")
	end
	local changed = 0
	CL.Changed:Connect(function()
		changed += 1
	end)
	local l, err, detail = CL.acquire({ owner = "Boss", priority = 80, releaseOn = { "respawn" }, fov = 10 })
	A.eq(l, nil, "no lease")
	A.eq(err, "adapter_error")
	A.truthy(string.find(detail, "on purpose", 1, true), "detail carries the error")
	A.eq(CL.current().owner, "Intro", "previous holder untouched")
	A.truthy(a:isActive(), "A still active")
	A.eq(#aReasons, 0, "A got no Released")
	A.eq(changed, 0, "no Changed")
	A.eq(engine.camera.FieldOfView, 30, "failed acquire wrote nothing")
	A.eq(engine:liveConnections(), baseConns, "nothing left connected")
	A.truthy(a:setFov(40), "A still writes")
	engine.adapter.connectRespawn = origRespawn
	-- an error AFTER some connections were made: they are rolled back
	local origDelay = engine.adapter.delay
	engine.adapter.delay = function()
		error("timer failure on purpose")
	end
	local gui = engine:newGui()
	local l2, err2 = CL.acquire({ owner = "Boss", priority = 80, releaseOn = { "respawn", "guiClosed" }, guiObject = gui, timeout = 3 })
	A.eq(l2, nil)
	A.eq(err2, "adapter_error")
	A.eq(engine:liveConnections(), baseConns, "respawn, camera and gui connections rolled back")
	A.eq(engine:liveTimers(), 0)
	engine.adapter.delay = origDelay
	-- an error with nothing held leaves nothing held
	a:release()
	engine:step()
	engine.adapter.now = function()
		error("clock failure on purpose")
	end
	local l3, err3 = CL.acquire({ owner = "Tip", priority = 1 })
	A.eq(l3, nil)
	A.eq(err3, "adapter_error")
	A.eq(CL.current(), nil, "no orphan holder")
	A.falsy(CL._debugCounts().snapshot, "no orphan snapshot")
	A.eq(CL._debugCounts().liveLeaseSignals, 0)
	engine.adapter.now = function()
		return engine.clock
	end
	local l4, err4 = CL.acquire({ owner = "Tip", priority = 1 })
	A.eq(err4, nil, "later acquires work")
	l4:release()
end

-- Fix 4: the new Humanoid replicates two render steps after CharacterAdded.
-- (clease-respawn: the "respawn" trigger now WAITS for the Humanoid, see
-- test_respawn_measured; the restore job's own late-Humanoid path is pinned
-- here through a release during the gap.)
T.fix4_late_humanoid_subject_applied_when_it_arrives = function()
	local engine = setup()
	local a = CL.acquire({ owner = "Intro", priority = 50 })
	a:setType("Scriptable")
	local focus = Fake.newInstance("Part", "focus")
	a:setSubject(focus)
	local h = engine:respawn(true)
	engine.humanoid = nil -- arrives later than right after the event
	a:release()
	local subjectWrites = engine.camera.writes.CameraSubject
	engine:step()
	engine:step()
	A.eq(engine.camera.CameraSubject, focus, "never written to nil while waiting")
	A.eq(engine.camera.writes.CameraSubject, subjectWrites, "no subject write while waiting")
	A.eq(engine.camera.CameraType, "Custom", "the rest is restored meanwhile")
	engine.humanoid = h
	engine:step()
	A.eq(engine.camera.CameraSubject, h, "subject set when the Humanoid exists")
	A.falsy(CL._debugCounts().restorePending, "job finished")
	A.eq(engine:liveBindings(), 0)
end

T.fix4_no_humanoid_ever_leaves_subject_and_warns = function()
	local engine = setup()
	local a = CL.acquire({ owner = "Intro", priority = 50 })
	local focus = Fake.newInstance("Part", "focus")
	a:setSubject(focus)
	engine:respawn(true)
	engine.humanoid = nil
	a:release()
	engine:step()
	engine:advance(CL.restoreDeadline + 1)
	engine:step()
	A.falsy(CL._debugCounts().restorePending, "gave up")
	A.eq(engine.camera.CameraSubject, focus, "subject left alone (documented)")
	local found = false
	for _, w in engine.warnings do
		if string.find(w, "no Humanoid", 1, true) then
			found = true
		end
	end
	A.truthy(found, "warning names the missing Humanoid")
end

return T
