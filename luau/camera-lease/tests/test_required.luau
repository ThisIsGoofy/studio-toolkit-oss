--!nonstrict
-- The twelve tests required by specs/camera-lease.md §4 (fake engine, Lune).
local CL = require("../src/CameraLease")
local Fake = require("./_fake")
local A = require("./_assert")

local T = {}

local function setup(opts)
	local engine = Fake.new(opts)
	CL._resetForTests(engine.adapter)
	return engine
end

-- acquire + write a full cutscene state through the lease
local function cutscene(engine, lease, tag: string)
	A.truthy(lease:setType("Scriptable"), "setType")
	A.truthy(lease:setCFrame({ tag = tag }), "setCFrame")
	A.truthy(lease:setSubject(Fake.newInstance("Part", tag .. "-focus")), "setSubject")
	A.truthy(lease:setFov(35), "setFov")
	A.eq(engine.camera.CameraType, "Scriptable", "cutscene type written")
end

local function reasonLog(lease)
	local log = {}
	lease.Released:Connect(function(r)
		table.insert(log, r)
	end)
	return log
end

local function restoreCase(endIt, expectedReason)
	local engine = setup()
	local before = engine:read()
	local lease, err = CL.acquire({ owner = "IntroCutscene", priority = 50, fov = 60, timeout = 5 })
	A.eq(err, nil, "acquire err")
	A.eq(engine.camera.FieldOfView, 60, "fov applied on acquire")
	local log = reasonLog(lease)
	cutscene(engine, lease, "intro")
	endIt(engine, lease)
	A.list(log, { expectedReason }, "Released reasons")
	A.state(engine:read(), before, "restored synchronously")
	engine:step()
	A.state(engine:read(), before, "still restored after the next frame")
	A.eq(CL.current(), nil, "nothing held")
	return engine
end

T.restore_after_complete = function()
	restoreCase(function(_, lease)
		A.eq(lease:release(), true, "release returns true")
	end, "released")
end

T.restore_after_skip = function()
	restoreCase(function(_, lease)
		A.eq(lease:release("skipped"), true, "release returns true")
	end, "skipped")
end

T.restore_after_timeout = function()
	local engine = setup()
	local before = engine:read()
	local lease = CL.acquire({ owner = "IntroCutscene", priority = 50, timeout = 12 })
	local log = reasonLog(lease)
	cutscene(engine, lease, "intro")
	engine:advance(11.9)
	A.truthy(lease:isActive(), "still held just before the timeout")
	A.eq(#log, 0, "no Released yet")
	engine:advance(0.2)
	A.list(log, { "timeout" }, "Released reasons")
	A.falsy(lease:isActive(), "ended")
	A.state(engine:read(), before, "restored at timeout")
	engine:step()
	A.state(engine:read(), before, "restored next frame")
end

T.preempt_restores_to_original_snapshot_not_intermediate = function()
	local engine = setup()
	-- original state is Scriptable, so the CFrame is part of the snapshot
	engine.camera.CameraType = "Scriptable"
	engine.camera.CFrame = { tag = "original" }
	engine.camera.FieldOfView = 55
	local before = engine:read()

	local a = CL.acquire({ owner = "Intro", priority = 50, fov = 40 })
	local logA = reasonLog(a)
	a:setCFrame({ tag = "intermediate-a" })
	a:setType("Custom")
	local b, errB = CL.acquire({ owner = "BossReveal", priority = 80 })
	A.eq(errB, nil, "higher priority acquires")
	A.list(logA, { "preempted" }, "A preempted")
	A.eq(CL.current().owner, "BossReveal", "B holds")
	b:setType("Scriptable")
	b:setCFrame({ tag = "intermediate-b" })
	b:setFov(30)
	b:release()
	A.state(engine:read(), before, "restored to the first snapshot", true)
	A.eq(engine.camera.CFrame.tag, "original", "CFrame from the first snapshot")
end

T.lower_priority_busy = function()
	local engine = setup()
	local a = CL.acquire({ owner = "Intro", priority = 50 })
	local fovBefore = engine.camera.FieldOfView
	local b, err = CL.acquire({ owner = "Tutorial", priority = 10, fov = 20 })
	A.eq(b, nil, "no lease")
	A.eq(err, "busy", "busy")
	A.eq(engine.camera.FieldOfView, fovBefore, "busy acquire wrote nothing")
	A.eq(CL.current().owner, "Intro", "holder kept")
	A.truthy(a:isActive(), "A active")
end

T.released_handle_cannot_write = function()
	local engine = setup()
	local a = CL.acquire({ owner = "Intro", priority = 50 })
	a:release()
	local writesBefore = #engine.camera.writeLog
	A.eq(a:setCFrame({ tag = "late" }), false, "setCFrame")
	A.eq(a:setSubject(Fake.newInstance("Part", "late")), false, "setSubject")
	A.eq(a:setType("Scriptable"), false, "setType")
	A.eq(a:setFov(20), false, "setFov")
	A.eq(#engine.camera.writeLog, writesBefore, "no camera write")
	-- a preempted handle cannot write either, even while another lease holds
	local b = CL.acquire({ owner = "Intro2", priority = 10 })
	local c = CL.acquire({ owner = "Boss", priority = 90 })
	A.falsy(b:isActive(), "B preempted")
	writesBefore = #engine.camera.writeLog
	A.eq(b:setFov(20), false, "preempted setFov")
	A.eq(b:setType("Scriptable"), false, "preempted setType")
	A.eq(#engine.camera.writeLog, writesBefore, "no camera write from preempted handle")
	A.truthy(c:setFov(45), "holder still writes")
end

T.respawn_replaced_camera = function()
	-- (1) the camera instance is replaced: the new camera gets the restore
	local engine = setup()
	engine.camera.FieldOfView = 65
	local before = engine:read()
	local a = CL.acquire({ owner = "Intro", priority = 50, releaseOn = { "respawn" } })
	local log = reasonLog(a)
	cutscene(engine, a, "intro")
	local oldCam = engine.camera
	local newCam = engine:replaceCamera()
	newCam.FieldOfView = 90 -- whatever the new camera started with
	A.list(log, { "respawn" }, "camera replaced ends with respawn")
	-- the restore ran synchronously inside the change signal, before the
	-- new camera's FieldOfView was set to 90 above; check after the re-assert
	engine:step()
	A.state(engine:read(), before, "new camera restored after re-assert")
	A.truthy(oldCam ~= engine.camera, "camera really replaced")

	-- (2) CharacterAdded: the snapshot's subject (old Humanoid) is destroyed,
	-- so the restore falls back to the current Humanoid
	engine = setup()
	local oldHumanoid = engine.humanoid
	A.eq(engine.camera.CameraSubject, oldHumanoid, "subject is the Humanoid")
	local b = CL.acquire({ owner = "Intro", priority = 50, releaseOn = { "respawn" } })
	local logB = reasonLog(b)
	cutscene(engine, b, "intro")
	local newHumanoid = engine:respawn()
	A.list(logB, { "respawn" }, "CharacterAdded ends with respawn")
	A.falsy(oldHumanoid._alive, "old Humanoid destroyed")
	A.eq(engine.camera.CameraSubject, newHumanoid, "subject falls back to the new Humanoid")
	A.eq(engine.camera.CameraType, "Custom", "type restored")
	A.eq(engine.camera.FieldOfView, 70, "fov restored")
	engine:step()
	A.eq(engine.camera.CameraSubject, newHumanoid, "after re-assert")

	-- (3) both: respawn and a replaced camera in the same moment
	engine = setup()
	local c = CL.acquire({ owner = "Intro", priority = 50, releaseOn = { "respawn" } })
	cutscene(engine, c, "intro")
	engine.camera = nil -- camera gone for a moment (CurrentCamera can be nil)
	local h3 = engine:respawn()
	A.falsy(c:isActive(), "ended")
	engine.cameraCount += 1
	engine:replaceCamera()
	engine.camera.CameraType = "Scriptable"
	engine.camera.CameraSubject = nil
	engine:step()
	A.eq(engine.camera.CameraType, "Custom", "re-assert reached the new camera")
	A.eq(engine.camera.CameraSubject, h3, "re-assert used the new Humanoid")
end

T.gui_closed = function()
	for _, how in { "disabled", "removed" } do
		local engine = setup()
		local before = engine:read()
		local gui = engine:newGui("DialogGui")
		local a, err = CL.acquire({ owner = "Dialog", priority = 40, releaseOn = { "guiClosed" }, guiObject = gui, fov = 50 })
		A.eq(err, nil, how .. ": acquire")
		local log = reasonLog(a)
		cutscene(engine, a, "dialog")
		if how == "disabled" then
			gui:setEnabled(false)
		else
			gui:remove()
		end
		A.list(log, { "guiClosed" }, how .. ": reason")
		A.state(engine:read(), before, how .. ": restored")
		A.eq(engine:liveConnections(), 0, how .. ": gui connections released")
	end
	-- a GUI that is already closed, or a missing guiObject, is refused
	local engine = setup()
	local closed = engine:newGui("ClosedGui")
	closed:setEnabled(false)
	local l1, e1 = CL.acquire({ owner = "Dialog", priority = 40, releaseOn = { "guiClosed" }, guiObject = closed })
	A.eq(l1, nil, "closed gui refused")
	A.eq(e1, "invalid", "closed gui err")
	local l2, e2 = CL.acquire({ owner = "Dialog", priority = 40, releaseOn = { "guiClosed" } })
	A.eq(l2, nil, "missing guiObject refused")
	A.eq(e2, "invalid", "missing guiObject err")
	A.eq(CL.current(), nil, "nothing held after refusals")
end

T.double_release_and_double_acquire = function()
	local engine = setup()
	local before = engine:read()
	local a, err = CL.acquire({ owner = "Intro", priority = 50 })
	A.eq(err, nil)
	local log = reasonLog(a)
	a:setFov(30)
	a:setType("Scriptable")
	-- same owner again: same lease, no second snapshot (the 30 must not be snapshotted)
	local again, err2 = CL.acquire({ owner = "Intro", priority = 99 })
	A.eq(again, a, "same lease returned")
	A.eq(err2, "already_held", "already_held")
	A.eq(CL.current().priority, 50, "priority unchanged")
	A.eq(a:release(), true, "first release")
	A.eq(a:release(), false, "second release is a no-op")
	A.eq(a:release("skipped"), false, "third release is a no-op")
	A.list(log, { "released" }, "Released fired once")
	A.state(engine:read(), before, "restored to the only snapshot")
end

T.fov_single_writer = function()
	local engine = setup()
	local function fovWrites()
		return engine.camera.writes.FieldOfView or 0
	end
	local a = CL.acquire({ owner = "Intro", priority = 50, fov = 40 })
	A.eq(fovWrites(), 1, "holder's fov written once on acquire")
	-- busy acquirers never write
	CL.acquire({ owner = "Low", priority = 10, fov = 10 })
	CL.acquire({ owner = "Tie", priority = 50, fov = 11 })
	A.eq(fovWrites(), 1, "busy acquires wrote nothing")
	A.eq(engine.camera.FieldOfView, 40)
	-- the holder writes
	A.truthy(a:setFov(45))
	A.eq(fovWrites(), 2)
	-- invalid values are refused, not written
	A.eq(a:setFov(0 / 0), false, "NaN refused")
	A.eq(a:setFov(-5), false, "negative refused")
	A.eq(a:setFov(500), false, "too large refused")
	A.eq(fovWrites(), 2, "no write for invalid fov")
	-- after preemption only the new holder writes
	local b = CL.acquire({ owner = "Boss", priority = 90, fov = 25 })
	A.eq(fovWrites(), 3, "new holder's fov")
	A.eq(a:setFov(60), false, "old holder refused")
	A.eq(fovWrites(), 3)
	A.eq(engine.camera.FieldOfView, 25)
	b:release()
	A.eq(engine.camera.FieldOfView, 70, "restored fov")
end

T.events_order = function()
	local engine = setup()
	local events = {}
	CL.Changed:Connect(function(info, reason)
		table.insert(events, "Changed:" .. (info and info.owner or "nil") .. ":" .. reason)
	end)
	local function track(lease)
		lease.Released:Connect(function(reason)
			-- the camera is already restored or handed over when Released fires
			table.insert(events, "Released:" .. lease.owner .. ":" .. reason)
		end)
	end
	local a = CL.acquire({ owner = "A", priority = 10, timeout = 3 })
	track(a)
	local b = CL.acquire({ owner = "B", priority = 20 })
	track(b)
	b:release("skipped")
	local c = CL.acquire({ owner = "C", priority = 5, timeout = 1 })
	track(c)
	engine:advance(1.5)
	local gui = engine:newGui()
	local d = CL.acquire({ owner = "D", priority = 5, releaseOn = { "guiClosed", "respawn" }, guiObject = gui })
	track(d)
	engine:respawn()
	local e = CL.acquire({ owner = "E", priority = 5 })
	track(e)
	e:release()
	A.list(events, {
		"Changed:A:acquired",
		"Released:A:preempted",
		"Changed:B:acquired",
		"Released:B:skipped",
		"Changed:nil:skipped",
		"Changed:C:acquired",
		"Released:C:timeout",
		"Changed:nil:timeout",
		"Changed:D:acquired",
		"Released:D:respawn",
		"Changed:nil:respawn",
		"Changed:E:acquired",
		"Released:E:released",
		"Changed:nil:released",
	}, "event order")
	-- Changed info carries owner, priority and since (the fake clock)
	local seen
	CL.Changed:Connect(function(info)
		seen = info
	end)
	engine:advance(2)
	CL.acquire({ owner = "F", priority = 7 })
	A.eq(seen.owner, "F")
	A.eq(seen.priority, 7)
	A.eq(seen.since, engine.clock, "since = adapter clock at acquire")
	A.eq(CL.current().since, engine.clock)
end

T.no_leaked_connections_after_release = function()
	local enders = {
		released = function(_, l)
			l:release()
		end,
		skipped = function(_, l)
			l:release("skipped")
		end,
		timeout = function(e)
			e:advance(10)
		end,
		respawn = function(e)
			e:respawn()
		end,
		camera_replaced = function(e)
			e:replaceCamera()
		end,
		guiClosed = function(e, _, gui)
			gui:setEnabled(false)
		end,
		guiRemoved = function(e, _, gui)
			gui:remove()
		end,
		preempted = function(_, l)
			local h = CL.acquire({ owner = "Boss", priority = 100 })
			h:release()
		end,
		destroyed = function()
			CL.destroy()
		end,
	}
	for name, ender in enders do
		local engine = setup()
		local gui = engine:newGui()
		local handlerConn
		local lease = CL.acquire({
			owner = "Intro",
			priority = 50,
			timeout = 5,
			releaseOn = { "respawn", "guiClosed" },
			guiObject = gui,
		})
		handlerConn = lease.Released:Connect(function() end)
		A.eq(engine:liveConnections(), 4, name .. ": respawn + camera + gui (enabled, removed) connected while held")
		A.eq(engine:liveTimers(), 1, name .. ": timer while held")
		ender(engine, lease, gui)
		A.falsy(lease:isActive(), name .. ": ended")
		A.eq(engine:liveConnections(), 0, name .. ": engine connections")
		A.eq(engine:liveTimers(), 0, name .. ": timers")
		A.falsy(handlerConn.Connected, name .. ": Released handlers disconnected after firing")
		local counts = CL._debugCounts()
		A.eq(counts.liveLeaseSignals, 0, name .. ": live lease signals")
		A.falsy(counts.holder, name .. ": no holder")
		A.falsy(counts.snapshot, name .. ": snapshot cleared")
		engine:step()
		A.eq(engine:liveBindings(), 0, name .. ": render bindings after the re-assert frame")
		A.falsy(CL._debugCounts().reassertPending, name .. ": no pending re-assert")
	end
end

return T
