--!nonstrict
--[[
Camera conflict, offline. Runs the CameraLease module (luau/camera-lease/src/CameraLease.luau)
in the package's offline fake engine (luau/camera-lease/tests/_fake.luau, the camera/clock/
render-step stand-in documented in the CameraLease README), with two game systems that want the
camera: a treasure-chest cutscene and a boss intro (a friendly giant snail).

Scenarios:
  without_lease : both systems write the camera directly; each snapshots on start and puts its
                  snapshot back on end (a common hand-written pattern);
  preempt       : the same schedule through CameraLease (the boss intro has higher priority);
  released, timeout, respawn, destroyed : one end path each.

Every frame (30 per fake second) records who holds the camera and the camera's state. Prints one
JSON object on stdout. Nothing here is the Roblox engine: it is Lune and a fake.
Usage: lune run sim.luau
]]
local serde = require("@lune/serde")
local CL = require("../../../luau/camera-lease/src/CameraLease")
local Fake = require("../../../luau/camera-lease/tests/_fake")

local DT = 1 / 30

local function name(v)
	if type(v) == "table" then
		return v.Name or v.tag or "?"
	end
	return if v == nil then nil else tostring(v)
end

local function stateOf(engine)
	local s = engine:read()
	return { type = s.type, fov = s.fov, view = name(s.cframe), subject = name(s.subject) }
end

-- Runs a timeline. `actions`: list of {t, label, fn(ctx)}; `holder(ctx)` names who holds the
-- camera at each frame; `tick(ctx)` runs every frame (systems that keep writing).
local function run(id, title, duration, actions, holder, tick, withLease)
	local engine = Fake.new()
	CL._resetForTests(engine.adapter)
	local ctx = { engine = engine, events = {}, refused = 0, notes = {} }
	function ctx.event(label, kind)
		table.insert(ctx.events, { t = engine.clock, label = label, kind = kind or "action" })
	end
	if withLease then
		CL.Changed:Connect(function(info, reason)
			if info == nil then
				ctx.event("camera handed back (" .. tostring(reason) .. ")", "restore")
			end
		end)
	end
	local initial = stateOf(engine)
	local frames = {}
	table.sort(actions, function(a, b)
		return a[1] < b[1]
	end)
	local nextAction = 1
	while engine.clock < duration - 1e-9 do
		while nextAction <= #actions and actions[nextAction][1] <= engine.clock + 1e-9 do
			local a = actions[nextAction]
			nextAction += 1
			ctx.event(a[2], "action")
			a[3](ctx)
		end
		if tick then
			tick(ctx)
		end
		engine:advance(DT)
		engine:step()
		local s = stateOf(engine)
		s.t = engine.clock
		s.holder = holder(ctx) or ""
		table.insert(frames, s)
	end
	return {
		id = id,
		title = title,
		with_lease = withLease,
		initial = initial,
		final = stateOf(engine),
		final_humanoid = name(engine.humanoid),
		frames = frames,
		events = ctx.events,
		refused_writes = ctx.refused,
		warnings = engine.warnings,
		live_connections = engine:liveConnections(),
		live_bindings = engine:liveBindings(),
		live_timers = engine:liveTimers(),
		notes = ctx.notes,
	}
end

local function leaseHolder()
	local c = CL.current()
	return c and c.owner or nil
end

-- A system using CameraLease: acquire, set a full shot, keep framing it every frame while held.
local function leased(ctx, key, opts, view, focus)
	local lease, err = CL.acquire(opts)
	ctx[key] = lease
	if not lease then
		ctx.event(opts.owner .. " acquire refused: " .. tostring(err), "refused")
		table.insert(ctx.notes, { owner = opts.owner, acquire_error = err })
		return
	end
	lease.Released:Connect(function(reason)
		ctx.event(opts.owner .. " lease ended: " .. reason, "ended")
	end)
	lease:setType("Scriptable")
	lease:setCFrame({ tag = view })
	lease:setSubject(Fake.newInstance("Part", focus))
	ctx[key .. "_view"] = view
end

local function keepFraming(ctx, key)
	local lease = ctx[key]
	if lease and ctx[key .. "_running"] ~= false then
		if not lease:setCFrame({ tag = ctx[key .. "_view"] }) then
			ctx.refused += 1
		end
	end
end

local function stop(ctx, key, reason)
	ctx[key .. "_running"] = false
	local lease = ctx[key]
	if lease then
		local first = lease:release(reason)
		if not first then
			ctx.event("release() returned false: the lease had already ended", "note")
		end
	end
end

local CUT = { owner = "TreasureCutscene", priority = 50, fov = 50 }
local BOSS = { owner = "BossIntro", priority = 80, fov = 40 }

local scenarios = {}

-- 1. without CameraLease: direct writes, snapshot-and-put-back on each end
do
	local ORDER = { "TreasureCutscene", "BossIntro" }
	local snaps = {}
	local function start(ctx, who, view, fov, focus)
		local cam = ctx.engine.camera
		snaps[who] = { cam.CameraType, cam.CFrame, cam.FieldOfView, cam.CameraSubject }
		cam.CameraType = "Scriptable"
		cam.CFrame = { tag = view }
		cam.FieldOfView = fov
		cam.CameraSubject = Fake.newInstance("Part", focus)
		snaps[who].running = true
		snaps[who].view = view
	end
	local function finish(ctx, who)
		local cam, s = ctx.engine.camera, snaps[who]
		cam.CameraType, cam.CFrame, cam.FieldOfView, cam.CameraSubject = s[1], s[2], s[3], s[4]
		s.running = false
	end
	-- "holder" without a lease: every system that believes it is driving the camera
	local function writers()
		local list = {}
		for _, who in ORDER do
			if snaps[who] and snaps[who].running then
				table.insert(list, who)
			end
		end
		return table.concat(list, " + ")
	end
	table.insert(scenarios, run("without_lease", "Without CameraLease (direct camera writes)", 6, {
		{ 0.5, "TreasureCutscene starts", function(ctx) start(ctx, "TreasureCutscene", "cutscene-shot", 50, "ChestFocus") end },
		{ 2.0, "BossIntro starts", function(ctx) start(ctx, "BossIntro", "boss-shot", 40, "SnailFocus") end },
		{ 3.0, "TreasureCutscene ends (puts back its snapshot)", function(ctx) finish(ctx, "TreasureCutscene") end },
		{ 4.5, "BossIntro ends (puts back its snapshot)", function(ctx) finish(ctx, "BossIntro") end },
	}, writers, function(ctx)
		for _, who in ORDER do -- each running system keeps framing its shot every frame
			local s = snaps[who]
			if s and s.running then
				ctx.engine.camera.CFrame = { tag = s.view }
			end
		end
	end, false))
end

-- 2. the same schedule with CameraLease: the boss intro preempts the cutscene
table.insert(scenarios, run("preempt", "With CameraLease: boss intro preempts the cutscene", 6, {
	{ 0.5, "TreasureCutscene acquires (priority 50)", function(ctx) leased(ctx, "cut", CUT, "cutscene-shot", "ChestFocus") end },
	{ 2.0, "BossIntro acquires (priority 80)", function(ctx) leased(ctx, "boss", BOSS, "boss-shot", "SnailFocus") end },
	{ 3.0, "TreasureCutscene ends: release()", function(ctx) stop(ctx, "cut") end },
	{ 4.5, "BossIntro ends: release()", function(ctx) stop(ctx, "boss") end },
}, leaseHolder, function(ctx)
	keepFraming(ctx, "cut")
	keepFraming(ctx, "boss")
end, true))

-- 3. released: one cutscene that finishes normally
table.insert(scenarios, run("released", "End path: released", 4, {
	{ 0.5, "TreasureCutscene acquires", function(ctx) leased(ctx, "cut", CUT, "cutscene-shot", "ChestFocus") end },
	{ 2.5, "TreasureCutscene ends: release()", function(ctx) stop(ctx, "cut") end },
}, leaseHolder, function(ctx) keepFraming(ctx, "cut") end, true))

-- 4. timeout: the boss intro forgets to release; its 1.5 s timeout ends it
table.insert(scenarios, run("timeout", "End path: timeout (the system never calls release)", 4, {
	{ 0.5, "BossIntro acquires with timeout = 1.5 s (and never releases)", function(ctx)
		leased(ctx, "boss", { owner = "BossIntro", priority = 80, fov = 40, timeout = 1.5 }, "boss-shot", "SnailFocus")
	end },
}, leaseHolder, function(ctx) keepFraming(ctx, "boss") end, true))

-- 5. respawn: the player's character respawns during the cutscene
table.insert(scenarios, run("respawn", "End path: respawn (releaseOn = respawn)", 4, {
	{ 0.5, "TreasureCutscene acquires with releaseOn = {respawn}", function(ctx)
		leased(ctx, "cut", { owner = "TreasureCutscene", priority = 50, fov = 50, releaseOn = { "respawn" } },
			"cutscene-shot", "ChestFocus")
	end },
	{ 1.8, "the character respawns (fake CharacterAdded)", function(ctx) ctx.engine:respawn() end },
}, leaseHolder, function(ctx) keepFraming(ctx, "cut") end, true))

-- 6. destroyed: the module is shut down while the cutscene holds the camera
table.insert(scenarios, run("destroyed", "End path: destroyed (CameraLease.destroy())", 4, {
	{ 0.5, "TreasureCutscene acquires", function(ctx) leased(ctx, "cut", CUT, "cutscene-shot", "ChestFocus") end },
	{ 1.5, "CameraLease.destroy()", function() CL.destroy() end },
	{ 2.2, "BossIntro tries to acquire after destroy", function(ctx) leased(ctx, "boss", BOSS, "boss-shot", "SnailFocus") end },
}, leaseHolder, function(ctx) keepFraming(ctx, "cut") end, true))

print(serde.encode("json", { schema = "demo.camera-conflict/v0", dt = DT, scenarios = scenarios }, false))
