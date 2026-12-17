--!nonstrict
--[[
RunnerCore: the end-path cases of the CameraLease runtime kit, written
against a small `env` so the same code runs in Play mode (Runner.client.luau)
and offline in Lune with the fake engine (tests/test_runner_core.luau).

While the lease is held, each case first reads the camera back after its
setters (and once more on the next frame) and FAILs if the written state is
not on the camera (review fix 1: a module whose setters report success
without writing must never pass). Then it drives one end path and checks
CameraType, CameraSubject and FieldOfView three times against the state read
just before the case:
  sync  inside the Released handler (the synchronous restore),
  f1    on the next rendered frame,
  f10   ten frames later,
and prints one line:
  CLEASE|<case>|PASS|<details>   or   CLEASE|<case>|FAIL|<details>
plus CLEASE|_start|INFO|... before and CLEASE|_done|INFO|... after.

Kit 0.3.0: every line's details start with nonce=<per-session random hex>,
and _start also names runner=<script name>; the parser uses them to bind a
session's lines together (see parser/clease_parse.py, "Session nonce").
The first 11 cases are the kit 0.2.0 cases, unchanged in name and checks;
7 more follow (CASES, README "End-path matrix"). They use "honest" checks:
the Released info (second argument) must tell the truth about the subject:
"done" means the subject was already right inside Released, "pending" is
allowed only while no local Humanoid exists, and a pending restore must
settle (CameraLease.RestoreSettled, complete) before the f1/f10 checks.
Run order: the CASES order, except "destroyed" (it tears the module down)
always runs last.

env (all functions):
  readCamera() -> {type, subject, fov, cframe}
  cframeEq(a, b) -> boolean           (tolerant compare: positions/rotations stored as float32)
  humanoid() -> Humanoid?            isAlive(inst) -> boolean
  scriptable                         (value: Enum.CameraType.Scriptable)
  makeCFrame(i) -> CFrame            makeFocus(name) -> Instance
  waitFrames(n)                      waitSeconds(s)          now() -> seconds
  newGui(name) -> gui                closeGui(gui, "disable"|"remove")
  requestRespawn(mode?, seconds?) -> ok, {gap}
      mode nil: one respawn, returns when the new character has a Humanoid
      "double": two respawns back to back; "slow": the server withholds the
      new Humanoid for `seconds`, returns at CharacterAdded, gap = no Humanoid then
  clearCharacter() -> boolean        (Player.Character = nil, returns once it is)
  startWriter({type, cframe, fov}) -> stop()   (a plain camera script, every frame)
  resetCamera({type, subject, fov})  replaceCamera()
  describe(v) -> string              emit(line)
]]

local RunnerCore = {}

RunnerCore.KIT_VERSION = "0.3.0"
RunnerCore.FOV_TOLERANCE = 1e-3
RunnerCore.END_WAIT_SECONDS = 15 -- how long a case waits for its lease to end
RunnerCore.SETTLE_WAIT_SECONDS = 8 -- how long an honest case waits for a pending restore
RunnerCore.SLOW_HUMANOID_SECONDS = 3 -- "slow" respawn: the Humanoid is withheld this long

-- The kit 0.2.0 cases first (same names, same checks), then the 0.3.0 cases.
RunnerCore.CASES = {
	"complete",
	"skip",
	"preempt",
	"busy",
	"timeout",
	"double_acquire",
	"gui_disabled",
	"gui_removed",
	"respawn",
	"camera_replaced",
	"destroyed",
	-- kit 0.3.0
	"queued_interrupt",
	"respawn_held_timeout",
	"respawn_twice",
	"timeout_during_respawn",
	"competing_writer",
	"preempt_during_respawn",
	"release_no_character",
}
RunnerCore.ORIGINAL_CASE_COUNT = 11
-- "destroyed" tears the module down: whatever is selected, it runs last.
RunnerCore.RUN_LAST = { destroyed = true }

local function clean(s: string): string
	s = string.gsub(s, "[|\r\n]", "/")
	return s
end

local function stateText(env, st): string
	return string.format("type=%s subject=%s fov=%s", env.describe(st.type), env.describe(st.subject), tostring(st.fov))
end

-- the state the camera must be in after the last lease ends
local function expectedState(env, baseline)
	local subject = baseline.subject
	if subject ~= nil and not env.isAlive(subject) then
		subject = env.humanoid()
	end
	return { type = baseline.type, subject = subject, fov = baseline.fov }
end

local function mismatches(env, actual, expected): { string }
	local out = {}
	if actual.type ~= expected.type then
		table.insert(out, "type " .. env.describe(actual.type) .. "!=" .. env.describe(expected.type))
	end
	if actual.subject ~= expected.subject then
		table.insert(out, "subject " .. env.describe(actual.subject) .. "!=" .. env.describe(expected.subject))
	end
	if type(actual.fov) ~= "number" or math.abs(actual.fov - expected.fov) > RunnerCore.FOV_TOLERANCE then
		table.insert(out, "fov " .. tostring(actual.fov) .. "!=" .. tostring(expected.fov))
	end
	return out
end

local CUTSCENE_FOV = 37

-- Reads the camera back and records a problem for every property that does
-- not hold `want` (fields: type, subject, fov, cframe; absent = not checked).
local function verifyHeld(ctx, want, label: string)
	local env = ctx.env
	local st = env.readCamera()
	if want.type ~= nil and st.type ~= want.type then
		table.insert(ctx.problems, label .. ": type " .. env.describe(st.type) .. "!=" .. env.describe(want.type))
	end
	if want.subject ~= nil and st.subject ~= want.subject then
		table.insert(ctx.problems, label .. ": subject " .. env.describe(st.subject) .. "!=" .. env.describe(want.subject))
	end
	if want.fov ~= nil and (type(st.fov) ~= "number" or math.abs(st.fov - want.fov) > RunnerCore.FOV_TOLERANCE) then
		table.insert(ctx.problems, label .. ": fov " .. tostring(st.fov) .. "!=" .. tostring(want.fov))
	end
	if want.cframe ~= nil and not env.cframeEq(st.cframe, want.cframe) then
		table.insert(ctx.problems, label .. ": cframe not applied")
	end
	ctx.heldChecks += 1
end

-- Cutscene writes through a lease. Each setter must return true AND the
-- camera must show the written state right after the setters (held) and on
-- the next rendered frame (held+1), while the lease is still held.
local function cutscene(ctx, lease, tag: string)
	local env = ctx.env
	local cf = env.makeCFrame(ctx.heldChecks + 1)
	ctx.expect(lease:setType(env.scriptable) == true, tag .. ": setType refused")
	ctx.expect(lease:setCFrame(cf) == true, tag .. ": setCFrame refused")
	ctx.expect(lease:setFov(CUTSCENE_FOV) == true, tag .. ": setFov refused")
	ctx.expect(lease:setSubject(ctx.focus) == true, tag .. ": setSubject refused")
	local want = { type = env.scriptable, subject = ctx.focus, fov = CUTSCENE_FOV, cframe = cf }
	verifyHeld(ctx, want, tag .. " held")
	env.waitFrames(1)
	if lease:isActive() then
		verifyHeld(ctx, want, tag .. " held+1")
	else
		table.insert(ctx.problems, tag .. ": lease ended before the held+1 check")
	end
end

local CASE_FUNCS = {}

CASE_FUNCS.complete = function(ctx, CL)
	local lease, err = CL.acquire({ owner = "KitIntro", priority = 50, fov = 50 })
	ctx.final(lease, err, "released")
	verifyHeld(ctx, { fov = 50 }, "acquire fov")
	cutscene(ctx, lease, "complete")
	ctx.env.waitFrames(5)
	ctx.expect(lease:release() == true, "release() did not return true")
end

CASE_FUNCS.skip = function(ctx, CL)
	local lease, err = CL.acquire({ owner = "KitIntro", priority = 50, fov = 50 })
	ctx.final(lease, err, "skipped")
	cutscene(ctx, lease, "skip")
	ctx.env.waitFrames(5)
	ctx.expect(lease:release("skipped") == true, "release('skipped') did not return true")
end

CASE_FUNCS.preempt = function(ctx, CL)
	local a, errA = CL.acquire({ owner = "KitIntro", priority = 50, fov = 50 })
	ctx.side(a, errA, "preempted")
	cutscene(ctx, a, "preempt/a")
	ctx.env.waitFrames(3)
	local b, errB = CL.acquire({ owner = "KitBossReveal", priority = 80, fov = 30 })
	ctx.final(b, errB, "released")
	verifyHeld(ctx, { fov = 30 }, "preempt acquire fov")
	ctx.expect(a:setFov(10) == false, "preempted handle could still write")
	verifyHeld(ctx, { fov = 30 }, "preempted handle wrote")
	cutscene(ctx, b, "preempt/b")
	ctx.env.waitFrames(3)
	b:release()
end

CASE_FUNCS.busy = function(ctx, CL)
	local a, errA = CL.acquire({ owner = "KitIntro", priority = 50, fov = 50 })
	ctx.final(a, errA, "released")
	verifyHeld(ctx, { fov = 50 }, "busy acquire fov")
	ctx.expect(a:setFov(45) == true, "busy: holder setFov refused")
	verifyHeld(ctx, { fov = 45 }, "busy holder write")
	local low, errLow = CL.acquire({ owner = "KitTip", priority = 10, fov = 20 })
	ctx.expect(low == nil and errLow == "busy", "lower priority: " .. tostring(errLow))
	local tie, errTie = CL.acquire({ owner = "KitTip", priority = 50, fov = 21 })
	ctx.expect(tie == nil and errTie == "busy", "equal priority: " .. tostring(errTie))
	verifyHeld(ctx, { fov = 45 }, "busy acquirer wrote")
	ctx.expect(CL.current() ~= nil and CL.current().owner == "KitIntro", "holder changed")
	a:release()
end

CASE_FUNCS.timeout = function(ctx, CL)
	local lease, err = CL.acquire({ owner = "KitIntro", priority = 50, timeout = 0.5 })
	ctx.final(lease, err, "timeout")
	cutscene(ctx, lease, "timeout")
	-- nothing else ends it: the driver waits for the timeout
end

CASE_FUNCS.double_acquire = function(ctx, CL)
	local a, errA = CL.acquire({ owner = "KitIntro", priority = 50, fov = 50 })
	ctx.final(a, errA, "released")
	cutscene(ctx, a, "double")
	local again, errAgain = CL.acquire({ owner = "KitIntro", priority = 90 })
	ctx.expect(again == a and errAgain == "already_held", "second acquire: " .. tostring(errAgain))
	ctx.expect(a:release() == true, "first release")
	ctx.expect(a:release() == false, "second release was not a no-op")
end

local function guiCase(how: string)
	return function(ctx, CL)
		local gui = ctx.env.newGui("KitDialog")
		local lease, err = CL.acquire({ owner = "KitDialog", priority = 40, releaseOn = { "guiClosed" }, guiObject = gui, fov = 50 })
		ctx.final(lease, err, "guiClosed")
		cutscene(ctx, lease, "gui")
		ctx.env.waitFrames(3)
		ctx.env.closeGui(gui, how)
	end
end
CASE_FUNCS.gui_disabled = guiCase("disable")
CASE_FUNCS.gui_removed = guiCase("remove")

CASE_FUNCS.respawn = function(ctx, CL)
	local lease, err = CL.acquire({ owner = "KitIntro", priority = 50, releaseOn = { "respawn" }, fov = 50 })
	ctx.final(lease, err, "respawn")
	cutscene(ctx, lease, "respawn")
	ctx.env.waitFrames(3)
	ctx.expect(ctx.env.requestRespawn() == true, "respawn did not happen (server LoadCharacter)")
	ctx.respawned = true
end

CASE_FUNCS.camera_replaced = function(ctx, CL)
	local lease, err = CL.acquire({ owner = "KitIntro", priority = 50, releaseOn = { "respawn" }, fov = 50 })
	ctx.final(lease, err, "respawn")
	cutscene(ctx, lease, "camera")
	ctx.env.waitFrames(3)
	ctx.env.replaceCamera()
end

CASE_FUNCS.destroyed = function(ctx, CL)
	local lease, err = CL.acquire({ owner = "KitIntro", priority = 50, fov = 50 })
	ctx.final(lease, err, "destroyed")
	cutscene(ctx, lease, "destroyed")
	ctx.env.waitFrames(3)
	CL.destroy()
	local late, lateErr = CL.acquire({ owner = "KitLate", priority = 1 })
	ctx.expect(late == nil and lateErr == "destroyed", "acquire after destroy: " .. tostring(lateErr))
end

-- ---------------------------------------------------------------------------
-- kit 0.3.0 cases ("honest" checks, see the header)
-- ---------------------------------------------------------------------------

local function waitUntil(env, pred, seconds: number): boolean
	local deadline = env.now() + seconds
	while not pred() do
		if env.now() >= deadline then
			return false
		end
		env.waitFrames(1)
	end
	return true
end

-- A second lease waits (outside CameraLease: there is no queue in the module,
-- a lower priority is refused "busy") and acquires from the Changed(nil)
-- that the first lease's interruption (its GUI removed) fires. The waiting
-- lease must get the ORIGINAL snapshot, so its release restores the start.
CASE_FUNCS.queued_interrupt = function(ctx, CL)
	ctx.honest = true
	local env = ctx.env
	local gui = env.newGui("KitDialog")
	local a, errA = CL.acquire({ owner = "KitDialog", priority = 50, releaseOn = { "guiClosed" }, guiObject = gui, fov = 50 })
	ctx.side(a, errA, "guiClosed")
	cutscene(ctx, a, "queued/a")
	local early, errEarly = CL.acquire({ owner = "KitQueued", priority = 40, fov = 45 })
	ctx.expect(early == nil and errEarly == "busy", "queued: lower priority while held: " .. tostring(errEarly))
	local queued = { lease = nil, err = nil, fired = 0 }
	local conn = CL.Changed:Connect(function(info, reason)
		if info == nil and queued.lease == nil then
			queued.fired += 1
			queued.reason = reason
			queued.lease, queued.err = CL.acquire({ owner = "KitQueued", priority = 40, fov = 45 })
		end
	end)
	table.insert(ctx.cleanup, function()
		conn:Disconnect()
	end)
	env.waitFrames(3)
	env.closeGui(gui, "remove")
	conn:Disconnect()
	ctx.expect(queued.fired == 1, "queued: Changed(nil) fired " .. queued.fired .. " times")
	ctx.expect(queued.reason == "guiClosed", "queued: Changed reason " .. tostring(queued.reason))
	ctx.final(queued.lease, queued.err, "released")
	ctx.detail("queued_acquired=" .. tostring(queued.lease ~= nil))
	verifyHeld(ctx, { fov = 45 }, "queued acquire fov")
	cutscene(ctx, queued.lease, "queued/b")
	env.waitFrames(3)
	ctx.expect(queued.lease:release() == true, "queued: release")
end

-- A lease WITHOUT releaseOn respawn is held across a respawn and ends by its
-- timeout; the restore must target the new character's Humanoid.
CASE_FUNCS.respawn_held_timeout = function(ctx, CL)
	ctx.honest = true
	local env = ctx.env
	local lease, err = CL.acquire({ owner = "KitIntro", priority = 50, timeout = 4, fov = 50 })
	ctx.final(lease, err, "timeout")
	cutscene(ctx, lease, "held_timeout")
	local ok = env.requestRespawn()
	ctx.expect(ok == true, "respawn did not happen (server LoadCharacter)")
	ctx.expect(lease:isActive(), "the lease ended at the respawn without releaseOn respawn")
	if lease:isActive() then
		verifyHeld(ctx, { type = env.scriptable, fov = CUTSCENE_FOV }, "held after respawn")
		ctx.detail("subject_after_respawn=" .. env.describe(env.readCamera().subject))
	end
end

-- releaseOn respawn, and the server respawns the character twice back to back.
CASE_FUNCS.respawn_twice = function(ctx, CL)
	ctx.honest = true
	local env = ctx.env
	local lease, err = CL.acquire({ owner = "KitIntro", priority = 50, releaseOn = { "respawn" }, fov = 50 })
	ctx.final(lease, err, "respawn")
	cutscene(ctx, lease, "respawn_twice")
	env.waitFrames(3)
	local ok = env.requestRespawn("double")
	ctx.expect(ok == true, "double respawn did not happen")
end

-- A lease (no releaseOn) times out while the new character has no Humanoid
-- yet (the server withholds it): Released must fire on time and say
-- restore=pending; the subject is set once the Humanoid arrives.
CASE_FUNCS.timeout_during_respawn = function(ctx, CL)
	ctx.honest = true
	local env = ctx.env
	local t0 = env.now()
	local lease, err = CL.acquire({ owner = "KitIntro", priority = 50, timeout = 2, fov = 50 })
	ctx.final(lease, err, "timeout")
	cutscene(ctx, lease, "timeout_respawn")
	local ok, info = env.requestRespawn("slow", RunnerCore.SLOW_HUMANOID_SECONDS)
	ctx.expect(ok == true, "slow respawn did not happen")
	local gap = info and info.gap == true
	ctx.detail("gap=" .. (if gap then "yes" else "no"))
	ctx.expect(gap, "setup: the new character already had its Humanoid at CharacterAdded (fixture did not withhold it)")
	ctx.expect(lease:isActive(), string.format("setup: the timeout fired before the respawn (%.2fs)", env.now() - t0))
	ctx.requirePendingIfNoHumanoid = true
end

local WRITER_FOV = 55

-- A plain script (not a lease) writes CameraType/CFrame/FieldOfView every
-- frame while the lease is held and after it ends. CameraLease is
-- cooperative: it cannot stop such a writer. Checked: the release still
-- restores synchronously (inside Released, before the writer's next frame),
-- the module stops writing after its one-frame re-assert (the writer's
-- values stay once it stops), and nothing stays held or pending.
CASE_FUNCS.competing_writer = function(ctx, CL)
	local env = ctx.env
	local lease, err = CL.acquire({ owner = "KitIntro", priority = 50, fov = 50 })
	ctx.final(lease, err, "released")
	cutscene(ctx, lease, "writer")
	local stop = env.startWriter({ type = env.scriptable, cframe = env.makeCFrame(99), fov = WRITER_FOV })
	local stopped = false
	local function stopWriter()
		if not stopped then
			stopped = true
			stop()
		end
	end
	table.insert(ctx.cleanup, stopWriter)
	env.waitFrames(3)
	local held = env.readCamera()
	ctx.detail("held_seen_fov=" .. tostring(held.fov))
	ctx.expect(lease:isActive(), "writer: the lease ended while held")
	ctx.expect(lease:release() == true, "writer: release")
	ctx.afterEnd = function()
		env.waitFrames(1)
		ctx.detail("f1_seen_fov=" .. tostring(env.readCamera().fov))
		stopWriter()
		env.waitFrames(10)
		local st = env.readCamera()
		if type(st.fov) ~= "number" or math.abs(st.fov - WRITER_FOV) > RunnerCore.FOV_TOLERANCE then
			table.insert(ctx.problems, "the module kept writing after its re-assert (fov " .. tostring(st.fov) .. ")")
		end
		ctx.expect(CL.current() == nil, "writer: still held")
		local expected = ctx.expectedNow()
		env.resetCamera(expected)
		env.waitFrames(2)
		local m = mismatches(env, env.readCamera(), expected)
		if #m > 0 then
			table.insert(ctx.problems, "cleanup: " .. table.concat(m, ", "))
		end
	end
end

-- releaseOn respawn; the server withholds the new Humanoid, so the lease
-- WAITS (respawnHumanoidWait); a higher-priority lease preempts it during
-- that wait. The waiting lease must end "preempted" (never a late
-- "respawn"), and the new holder's release restores the new Humanoid.
CASE_FUNCS.preempt_during_respawn = function(ctx, CL)
	ctx.honest = true
	local env = ctx.env
	local a, errA = CL.acquire({ owner = "KitIntro", priority = 50, releaseOn = { "respawn" }, fov = 50 })
	ctx.side(a, errA, "preempted")
	cutscene(ctx, a, "preempt_respawn/a")
	env.waitFrames(3)
	local ok, info = env.requestRespawn("slow", 1.5)
	ctx.expect(ok == true, "slow respawn did not happen")
	local gap = info and info.gap == true
	ctx.detail("gap=" .. (if gap then "yes" else "no"))
	ctx.expect(gap, "setup: the new character already had its Humanoid at CharacterAdded (fixture did not withhold it)")
	ctx.expect(a:isActive(), "the lease did not wait for the new Humanoid")
	local b, errB = CL.acquire({ owner = "KitBossReveal", priority = 80, fov = 30 })
	ctx.final(b, errB, "released")
	verifyHeld(ctx, { fov = 30 }, "preempt_respawn acquire fov")
	ctx.expect(waitUntil(env, function()
		return env.humanoid() ~= nil
	end, 6), "the withheld Humanoid never arrived")
	env.waitFrames(10) -- a late "respawn" end of the preempted lease would show here
	cutscene(ctx, b, "preempt_respawn/b")
	b:release()
end

-- The local character is removed (Player.Character = nil) during the lease;
-- the release cannot restore the subject (no Humanoid anywhere) and must say
-- restore=pending; the next character's Humanoid is restored when it exists.
CASE_FUNCS.release_no_character = function(ctx, CL)
	ctx.honest = true
	ctx.requirePending = true
	local env = ctx.env
	local lease, err = CL.acquire({ owner = "KitIntro", priority = 50, fov = 50 })
	ctx.final(lease, err, "released")
	cutscene(ctx, lease, "no_character")
	ctx.expect(env.clearCharacter() == true, "setup: the character was not removed")
	ctx.expect(lease:release() == true, "no_character: release")
	env.waitFrames(2)
	ctx.expect(env.requestRespawn() == true, "respawn did not happen (server LoadCharacter)")
end

local function runOne(CL, env, name: string, nonce: string)
	local ctx = { env = env, problems = {}, watched = {}, finalLease = nil, heldChecks = 0, cleanup = {}, extra = {} }
	ctx.focus = env.makeFocus("KitFocus")
	local baseline = env.readCamera()
	ctx.baseline = baseline
	ctx.baselineHumanoid = env.humanoid()

	function ctx.expect(cond, msg: string)
		if not cond then
			table.insert(ctx.problems, msg)
		end
	end
	function ctx.detail(token: string)
		table.insert(ctx.extra, token)
	end
	-- honest cases: the subject the restore must target, given `humanoid`
	-- as the local Humanoid at that moment (CameraLease's rule: a subject
	-- that was the local Humanoid becomes the CURRENT local Humanoid)
	local function expectedSubject(humanoid)
		local subject = baseline.subject
		if subject ~= nil and subject == ctx.baselineHumanoid then
			return humanoid
		end
		if subject ~= nil and not env.isAlive(subject) then
			return humanoid
		end
		return subject
	end
	function ctx.expectedNow()
		return { type = baseline.type, subject = expectedSubject(env.humanoid()), fov = baseline.fov }
	end

	-- every RestoreSettled during the case (kit 0.3.0 module API)
	local settledLog = {}
	local settledConn = nil
	if type(CL.RestoreSettled) == "table" and CL.RestoreSettled.Connect then
		settledConn = CL.RestoreSettled:Connect(function(result)
			table.insert(settledLog, result)
		end)
	end

	local function watch(lease, err, expectedReason, isFinal)
		if lease == nil then
			error("acquire failed: " .. tostring(err))
		end
		local w = { lease = lease, expected = expectedReason, reasons = {}, sync = nil }
		lease.Released:Connect(function(reason, info)
			table.insert(w.reasons, reason)
			if isFinal then
				w.sync = env.readCamera()
				w.info = info
				w.syncHumanoid = env.humanoid()
			end
		end)
		table.insert(ctx.watched, w)
		if isFinal then
			ctx.finalWatch = w
		end
		return w
	end
	function ctx.final(lease, err, reason)
		watch(lease, err, reason, true)
	end
	function ctx.side(lease, err, reason)
		watch(lease, err, reason, false)
	end

	local ok, err = pcall(CASE_FUNCS[name], ctx, CL)
	if not ok then
		table.insert(ctx.problems, "error: " .. tostring(err))
	end

	-- wait for the final lease to end (timeout, signals may be deferred)
	local w = ctx.finalWatch
	if w then
		local deadline = env.now() + RunnerCore.END_WAIT_SECONDS
		while #w.reasons == 0 and env.now() < deadline do
			env.waitFrames(1)
		end
	end

	local details = {}
	for _, wl in ctx.watched do
		local got = table.concat(wl.reasons, ",")
		if got ~= wl.expected then
			table.insert(ctx.problems, string.format("%s reason '%s' expected '%s'", wl.lease.owner, got, wl.expected))
		end
		table.insert(details, wl.lease.owner .. "=" .. (got ~= "" and got or "none"))
	end

	if w and ctx.honest and #w.reasons > 0 then
		-- honest sync: type and FOV always; the subject as the release info says
		local info = w.info
		if not w.sync then
			table.insert(ctx.problems, "sync: no state captured")
		else
			local want = { type = baseline.type, subject = w.sync.subject, fov = baseline.fov }
			local m = mismatches(env, w.sync, want)
			if #m > 0 then
				table.insert(ctx.problems, "sync: " .. table.concat(m, ", "))
			end
		end
		if type(info) ~= "table" then
			table.insert(ctx.problems, "sync: Released gave no release info")
		else
			table.insert(details, "restore=" .. tostring(info.restore) .. "/" .. tostring(info.subject))
			if info.respawnWait and info.respawnWait > 0 then
				table.insert(details, string.format("respawn_wait=%.3f", info.respawnWait))
			end
			local wantSubject = expectedSubject(w.syncHumanoid)
			if info.restore == "done" then
				if w.sync and w.sync.subject ~= wantSubject then
					table.insert(ctx.problems, "sync: subject " .. env.describe(w.sync.subject) .. "!=" .. env.describe(wantSubject) .. " (info says done)")
				end
			elseif info.restore == "pending" then
				if wantSubject ~= nil then
					table.insert(ctx.problems, "sync: info says pending although " .. env.describe(wantSubject) .. " existed")
				end
				if w.sync and w.sync.subject ~= nil and not env.isAlive(w.sync.subject) then
					table.insert(ctx.problems, "sync: stale subject " .. env.describe(w.sync.subject))
				end
			else
				table.insert(ctx.problems, "sync: release info restore=" .. tostring(info.restore))
			end
			if ctx.requirePending and info.restore ~= "pending" then
				table.insert(ctx.problems, "sync: expected restore=pending (no character), got " .. tostring(info.restore))
			end
			if ctx.requirePendingIfNoHumanoid and w.syncHumanoid == nil and info.restore ~= "pending" then
				table.insert(ctx.problems, "sync: no Humanoid at the release but restore=" .. tostring(info.restore))
			end
			if info.restore == "pending" then
				-- the pending restore must finish on its own
				local mine = nil
				waitUntil(env, function()
					for _, r in settledLog do
						if r.owner == w.lease.owner and r.reason == w.reasons[1] then
							mine = r
							return true
						end
					end
					return false
				end, RunnerCore.SETTLE_WAIT_SECONDS)
				if mine == nil then
					table.insert(ctx.problems, "settle: the pending restore did not settle")
				else
					table.insert(details, "settled=" .. tostring(mine.why))
					if not mine.complete then
						table.insert(ctx.problems, "settle: " .. tostring(mine.why))
					end
				end
			end
		end
	elseif w and not ctx.honest then
		if w.sync then
			local m = mismatches(env, w.sync, expectedState(env, baseline))
			if #m > 0 then
				table.insert(ctx.problems, "sync: " .. table.concat(m, ", "))
			end
			if type(w.info) == "table" and w.info.restore ~= nil then
				table.insert(details, "restore=" .. tostring(w.info.restore) .. "/" .. tostring(w.info.subject))
			end
		elseif #w.reasons > 0 then
			table.insert(ctx.problems, "sync: no state captured")
		end
	end

	if w and ctx.afterEnd then
		local okA, errA = pcall(ctx.afterEnd)
		if not okA then
			table.insert(ctx.problems, "error: " .. tostring(errA))
		end
		table.insert(details, "after=" .. stateText(env, env.readCamera()))
	elseif w then
		local function expectedNowOrState()
			return if ctx.honest then ctx.expectedNow() else expectedState(env, baseline)
		end
		env.waitFrames(1)
		local m1 = mismatches(env, env.readCamera(), expectedNowOrState())
		if #m1 > 0 then
			table.insert(ctx.problems, "f1: " .. table.concat(m1, ", "))
		end
		env.waitFrames(9)
		local after = env.readCamera()
		local m10 = mismatches(env, after, expectedNowOrState())
		if #m10 > 0 then
			table.insert(ctx.problems, "f10: " .. table.concat(m10, ", "))
		end
		table.insert(details, "after=" .. stateText(env, after))
	end
	for _, token in ctx.extra do
		table.insert(details, token)
	end
	for _, fn in ctx.cleanup do
		pcall(fn)
	end
	if settledConn then
		settledConn:Disconnect()
	end

	local cur = (name ~= "destroyed") and CL.current() or nil
	if cur ~= nil then
		table.insert(ctx.problems, "still held by " .. tostring(cur.owner))
		pcall(CL.destroy) -- leave the camera usable; later cases will report 'destroyed'
	end

	if ctx.heldChecks == 0 then
		table.insert(ctx.problems, "no held-state check ran")
	end
	table.insert(details, 1, "held_checks=" .. ctx.heldChecks)
	table.insert(details, 1, "before=" .. stateText(env, baseline))
	local verdict = (#ctx.problems == 0) and "PASS" or "FAIL"
	if #ctx.problems > 0 then
		table.insert(details, 1, "problems=" .. table.concat(ctx.problems, "; "))
	end
	table.insert(details, 1, "nonce=" .. nonce)
	env.emit("CLEASE|" .. name .. "|" .. verdict .. "|" .. clean(table.concat(details, " ")))
	return verdict
end

local function makeNonce(): string
	local parts = {}
	for _ = 1, 8 do
		table.insert(parts, string.format("%04x", math.random(0, 0xffff)))
	end
	return table.concat(parts)
end
RunnerCore.makeNonce = makeNonce

-- Runs the selected cases (default: all; CASES order, "destroyed" last).
-- opts: session, cases, nonce (default: random hex), runner (script name
-- printed in _start). Returns passed, failed.
-- The cases `wanted` selects (nil: all), in run order.
function RunnerCore.runOrder(wanted: { string }?): { string }
	local selected, last = {}, {}
	for _, name in RunnerCore.CASES do
		if wanted == nil or table.find(wanted, name) then
			table.insert(if RunnerCore.RUN_LAST[name] then last else selected, name)
		end
	end
	for _, name in last do
		table.insert(selected, name)
	end
	return selected
end

function RunnerCore.run(CL, env, opts)
	opts = opts or {}
	local selected = RunnerCore.runOrder(opts.cases)
	local session = opts.session or tostring(math.floor(env.now() * 1000))
	local nonce = clean(opts.nonce or makeNonce())
	local runner = clean(opts.runner or "offline")
	env.emit(string.format("CLEASE|_start|INFO|nonce=%s session=%s kit=%s runner=%s cases=%s", nonce, clean(session),
		RunnerCore.KIT_VERSION, runner, table.concat(selected, ",")))
	local passed, failed = 0, 0
	for _, name in selected do
		local ok, verdict = pcall(runOne, CL, env, name, nonce)
		if not ok then
			env.emit("CLEASE|" .. name .. "|FAIL|nonce=" .. nonce .. " " .. clean("runner error: " .. tostring(verdict)))
			verdict = "FAIL"
		end
		if verdict == "PASS" then
			passed += 1
		else
			failed += 1
		end
		env.waitFrames(5)
	end
	env.emit(string.format("CLEASE|_done|INFO|nonce=%s session=%s passed=%d failed=%d", nonce, clean(session), passed, failed))
	return passed, failed
end

return RunnerCore
