--!nonstrict
--[[
CameraLease (Stream G, spec: specs/camera-lease.md v0)

One owner of the client camera at a time, chosen by priority, with the camera
restored on every end path (released, skipped, preempted, timeout, respawn,
guiClosed, destroyed).

	local CameraLease = require(path.CameraLease)
	local lease, err = CameraLease.acquire({
		owner = "IntroCutscene", priority = 50, timeout = 12,
		releaseOn = {"respawn", "guiClosed"}, guiObject = someScreenGui, fov = 60,
	})
	lease:setCFrame(cf) lease:setSubject(inst) lease:setType(enum) lease:setFov(n)
	lease:release(reason?)          -- idempotent; reason nil|"released"|"skipped"
	lease.Released:Connect(function(reason, info) end)   -- info: see "Release info" below
	CameraLease.current()           -- {owner, priority, since} | nil
	CameraLease.Changed:Connect(function(info, reason) end)
	CameraLease.RestoreSettled:Connect(function(result) end)  -- a restore job finished

Release info (second argument of Released, also lease.releaseInfo):
	restore  "done"          type, FOV, CFrame (Scriptable start only) AND subject
	                         were written before Released fired
	         "pending"       something could not be written yet (no camera, or the
	                         subject needs the local Humanoid and none exists); the
	                         restore job finishes it on later render steps, bounded by
	                         CameraLease.restoreDeadline, then RestoreSettled fires
	         "carried_over"  preempted: nothing restored, the snapshot passed to the
	                         new holder
	         "none"          the lease was not the holder (e.g. a reset module)
	subject  "snapshot"          the saved CameraSubject was written back
	         "current_humanoid"  the saved subject was the local character's Humanoid
	                             (or is gone): the CURRENT local Humanoid was written
	         "pending"           not written yet (see restore = "pending")
	         nil                 nothing restored
	respawnWait         seconds the respawn trigger waited for the new Humanoid (0: none)
	respawnWaitExpired  true when that wait hit CameraLease.respawnHumanoidWait

Respawn (measured in Studio 0.751): when CharacterAdded fires on the client the
old Humanoid is already out of the DataModel and the new one may not exist yet.
A subject that was the local character's Humanoid is restored to the CURRENT
local Humanoid (never the stale one, even if it is still in the DataModel).
The "respawn" trigger therefore does not end the lease while that Humanoid is
missing: it checks on each render step and ends the lease as soon as the
Humanoid exists, at most CameraLease.respawnHumanoidWait seconds after the
trigger; on expiry it ends anyway with restore = "pending" and respawnWaitExpired.
Meanwhile the lease is still the holder (it can be preempted, time out or be
released; that reason then wins). Other end paths never wait: they report
"pending" instead of pretending the subject was restored.

CFrame limitation: the CFrame is snapshotted only when the camera was Scriptable
at the first acquire. From Custom/Follow/... the restore writes CameraType,
CameraSubject and FieldOfView; the camera scripts then place the camera, so the
cutscene's last CFrame is visible for at most the frame of the release.

All engine access goes through an adapter (see RobloxAdapter.luau for the
interface). In Roblox the adapter is created lazily from the sibling
RobloxAdapter module; tests pass a fake with CameraLease._resetForTests(adapter).

Nothing in this module yields. Signal handlers run in their own coroutine, so a
handler that yields or errors never stalls or breaks a release. Released still
fires synchronously inside the end path; only the "respawn" trigger may start
that end path a few render steps after CharacterAdded (see Respawn below).

Type annotations are written for readers; the file is marked nonstrict because
no Luau type checker was available to verify a strict pass.
]]

export type Info = { owner: string, priority: number, since: number }

local VALID_TRIGGERS = { respawn = true, guiClosed = true }
local MANUAL_REASONS = { released = true, skipped = true }
local ADAPTER_FUNCTIONS = {
	"getCamera",
	"connectCameraChanged",
	"connectRespawn",
	"connectGuiClosed",
	"isGuiOpen",
	"isAlive",
	"getHumanoid",
	"isScriptable",
	"onNextRender",
	"delay",
	"now",
	"warn",
}

local CameraLease = {}

-- Seconds (adapter clock) a pending restore keeps retrying on render steps
-- when there is no camera, or no Humanoid for a destroyed snapshot subject.
CameraLease.restoreDeadline = 5

-- Seconds (adapter clock) the "respawn" trigger waits, checking on render
-- steps, for the new character's Humanoid before it ends the lease anyway.
CameraLease.respawnHumanoidWait = 2

-- ---------------------------------------------------------------------------
-- module state (the singleton)
-- ---------------------------------------------------------------------------
local state -- assigned by freshState()

local function freshState(adapter)
	return {
		adapter = adapter,
		holder = nil, -- the active lease
		holderToken = nil, -- its token; every write compares against it
		nextToken = 0,
		snapshot = nil, -- taken by the first acquire while nothing is held
		version = 0, -- bumps on every holder change
		reassertCancel = nil, -- cancels the restore job's next render-step binding
		restoreJob = nil, -- pending restore (original snapshot not fully applied/re-asserted yet)
		destroyed = false,
		liveLeaseSignals = 0, -- Released signals not yet torn down (for tests)
	}
end

local function warnf(fmt: string, ...)
	local msg = string.format("CameraLease: " .. fmt, ...)
	local a = state and state.adapter
	if a and a.warn then
		pcall(a.warn, msg)
	end
end

local function isFiniteNumber(v): boolean
	return type(v) == "number" and v == v and v ~= math.huge and v ~= -math.huge
end

local function validFov(v): boolean
	return isFiniteNumber(v) and v >= 1 and v <= 120
end

-- ---------------------------------------------------------------------------
-- a small signal: handlers run in their own coroutine, errors are reported
-- ---------------------------------------------------------------------------
local function runHandler(fn, ...)
	local co = coroutine.create(fn)
	local ok, err = coroutine.resume(co, ...)
	if not ok then
		warnf("handler error: %s", tostring(err))
	end
end

local function newSignal()
	local signal = { _handlers = {} }

	function signal:Connect(fn)
		assert(type(fn) == "function", "Connect expects a function")
		local conn = { Connected = true }
		local entry = { fn = fn, conn = conn }
		table.insert(self._handlers, entry)
		local handlers = self._handlers
		function conn:Disconnect()
			if not conn.Connected then
				return
			end
			conn.Connected = false
			local idx = table.find(handlers, entry)
			if idx then
				table.remove(handlers, idx)
			end
		end
		return conn
	end

	function signal:Once(fn)
		local conn
		conn = self:Connect(function(...)
			conn:Disconnect()
			fn(...)
		end)
		return conn
	end

	function signal:_fire(...)
		-- snapshot: handlers connected while firing are not called this time,
		-- handlers disconnected while firing are skipped
		local list = table.clone(self._handlers)
		for _, entry in list do
			if entry.conn.Connected then
				runHandler(entry.fn, ...)
			end
		end
	end

	function signal:_disconnectAll()
		for _, entry in table.clone(self._handlers) do
			entry.conn:Disconnect()
		end
	end

	function signal:_count(): number
		return #self._handlers
	end

	return signal
end

CameraLease.Changed = newSignal()

-- ---------------------------------------------------------------------------
-- adapter
-- ---------------------------------------------------------------------------
local function checkAdapter(adapter)
	if type(adapter) ~= "table" then
		error("CameraLease: adapter must be a table", 3)
	end
	for _, name in ADAPTER_FUNCTIONS do
		if type(adapter[name]) ~= "function" then
			error("CameraLease: adapter is missing function '" .. name .. "'", 3)
		end
	end
end

local function getAdapter()
	if state.adapter then
		return state.adapter
	end
	-- Lazily build the Roblox adapter from the sibling module, only inside Roblox.
	if typeof(script) == "Instance" then
		local holder = script.Parent
		local mod = holder and holder:FindFirstChild("RobloxAdapter")
		if mod then
			local adapter = require(mod).new()
			checkAdapter(adapter)
			state.adapter = adapter
			return adapter
		end
	end
	return nil
end

-- ---------------------------------------------------------------------------
-- snapshot / restore
-- ---------------------------------------------------------------------------
local function setProp(cam, prop: string, value)
	local ok, err = pcall(function()
		cam[prop] = value
	end)
	if not ok then
		warnf("could not set %s: %s", prop, tostring(err))
	end
	return ok
end

local function currentHumanoid(adapter)
	local ok, humanoid = pcall(adapter.getHumanoid)
	if ok then
		return humanoid
	end
	return nil
end

local function takeSnapshot(adapter, cam)
	local snap = {
		cameraType = cam.CameraType,
		subject = cam.CameraSubject,
		fov = cam.FieldOfView,
		cframe = nil,
		-- the subject was the local character's Humanoid: restore whatever
		-- Humanoid the local character has THEN (it respawns)
		subjectWasLocalHumanoid = false,
	}
	if snap.subject ~= nil then
		snap.subjectWasLocalHumanoid = currentHumanoid(adapter) == snap.subject
	end
	if adapter.isScriptable(snap.cameraType) then
		snap.cframe = cam.CFrame
	end
	return snap
end

-- Resolves the subject to restore: returns (true, subject, status) when it
-- can be written, (false, nil, "pending") when it needs the local Humanoid and
-- none exists yet: then CameraSubject is NOT written (never set to nil, never
-- the stale Humanoid) and the restore job keeps trying on render steps until
-- a Humanoid exists or the deadline. Status: "snapshot" | "current_humanoid".
local function resolveSubject(adapter, snap)
	local subject = snap.subject
	if subject == nil then
		return true, nil, "snapshot"
	end
	if not snap.subjectWasLocalHumanoid then
		local okAlive, alive = pcall(adapter.isAlive, subject)
		if okAlive and alive then
			return true, subject, "snapshot"
		end
	end
	local humanoid = currentHumanoid(adapter)
	if humanoid == nil then
		return false, nil, "pending"
	end
	return true, humanoid, if humanoid == subject then "snapshot" else "current_humanoid"
end

-- Applies type, FOV and (Scriptable snapshots) CFrame to the CURRENT camera,
-- which may be a replacement. Returns false when there is no camera.
local function applyCore(adapter, cam, snap)
	setProp(cam, "CameraType", snap.cameraType)
	setProp(cam, "FieldOfView", snap.fov)
	if snap.cframe ~= nil then
		setProp(cam, "CFrame", snap.cframe)
	end
end

local function trySubject(adapter, cam, job): boolean
	local ok, subject, status = resolveSubject(adapter, job.snap)
	if ok then
		setProp(cam, "CameraSubject", subject)
	end
	job.subjectStatus = status
	return ok
end

--[[
Restore job: holds the ORIGINAL snapshot from the moment the last lease ends
until it has really been applied, re-asserted for one frame, and its subject
written. Steps:
  * synchronous attempt inside the end (release/timeout/...);
  * then once per render step: if nothing was applied yet (no camera), try
    again; the first render step after a successful apply is the one-frame
    re-assert (type, FOV, CFrame, subject); after that only a still-missing
    subject (Humanoid not there yet) is retried;
  * a deadline (CameraLease.restoreDeadline seconds on the adapter clock)
    bounds the retries; on expiry a warning names what was never applied.
A new acquire while a job is pending cancels it and takes the job's original
snapshot instead of reading the (possibly still cutscene) live camera.
When a job ends, CameraLease.RestoreSettled fires once with
	{ complete, why = "done"|"deadline"|"superseded"|"reset", subject,
	  pendingAtRelease, owner, reason, elapsed }
]]
CameraLease.RestoreSettled = newSignal()

local function settle(job, why: string)
	if job == nil or job.settled then
		return
	end
	job.settled = true
	local a = state.adapter
	local okNow, now = false, nil
	if a ~= nil then
		okNow, now = pcall(a.now)
	end
	CameraLease.RestoreSettled:_fire({
		complete = why == "done",
		why = why,
		subject = job.subjectStatus,
		pendingAtRelease = job.pendingAtRelease,
		owner = job.owner,
		reason = job.reason,
		elapsed = if okNow then now - job.started else nil,
	})
end

local function stopJob()
	local job = state.restoreJob
	state.restoreJob = nil
	local cancel = state.reassertCancel
	state.reassertCancel = nil
	if cancel then
		pcall(cancel)
	end
	return job
end

local function jobTick(job, isFrame: boolean): boolean
	local adapter = state.adapter
	local okCam, cam = pcall(adapter.getCamera)
	if not okCam then
		cam = nil
	end
	if cam ~= nil then
		if not job.applied or (isFrame and not job.reasserted) then
			if job.applied and isFrame then
				job.reasserted = true
			end
			applyCore(adapter, cam, job.snap)
			job.subjectDone = trySubject(adapter, cam, job)
			job.applied = true
		elseif not job.subjectDone then
			job.subjectDone = trySubject(adapter, cam, job)
		end
	end
	return job.applied and job.reasserted and job.subjectDone
end

local function scheduleJobFrame(s, job)
	local cancel
	local ok, res = pcall(s.adapter.onNextRender, function()
		if s ~= state or s.restoreJob ~= job then
			return -- reset, or replaced/cancelled by an acquire
		end
		s.reassertCancel = nil
		if jobTick(job, true) then
			s.restoreJob = nil
			settle(job, "done")
			return
		end
		local okNow, now = pcall(s.adapter.now)
		if okNow and now > job.deadline then
			s.restoreJob = nil
			warnf("restore gave up after %ss: %s", tostring(CameraLease.restoreDeadline),
				if not job.applied then "no camera appeared" else "no Humanoid for CameraSubject")
			settle(job, "deadline")
			return
		end
		scheduleJobFrame(s, job)
	end)
	if ok then
		cancel = res
		s.reassertCancel = cancel
	else
		warnf("could not schedule the restore re-assert: %s", tostring(res))
	end
end

-- Starts the restore job and makes its synchronous attempt. Returns the job:
-- job.applied (type/FOV/CFrame written), job.subjectDone, job.subjectStatus.
local function restoreNow(snap, owner: string, reason: string)
	settle(stopJob(), "superseded")
	local s = state
	local okNow, now = pcall(s.adapter.now)
	now = if okNow then now else 0
	local job = {
		snap = snap,
		applied = false,
		reasserted = false,
		subjectDone = false,
		subjectStatus = "pending",
		deadline = now + CameraLease.restoreDeadline,
		started = now,
		owner = owner,
		reason = reason,
		settled = false,
	}
	s.restoreJob = job
	jobTick(job, false)
	job.pendingAtRelease = not (job.applied and job.subjectDone)
	if not job.applied then
		warnf("no camera to restore; retrying on render steps")
	elseif not job.subjectDone then
		warnf("no local Humanoid for CameraSubject yet; restoring it when one exists (Released reports restore = 'pending')")
	end
	scheduleJobFrame(s, job)
	return job
end

-- ---------------------------------------------------------------------------
-- leases
-- ---------------------------------------------------------------------------
local Lease = {}
Lease.__index = Lease

local function currentInfo(): Info?
	local h = state.holder
	if h == nil then
		return nil
	end
	return { owner = h.owner, priority = h.priority, since = h.since }
end

local function teardownLease(lease)
	for _, conn in lease._conns do
		pcall(function()
			conn:Disconnect()
		end)
	end
	table.clear(lease._conns)
	if lease._cancelTimer then
		pcall(lease._cancelTimer)
		lease._cancelTimer = nil
	end
	if lease._respawnCancel then
		pcall(lease._respawnCancel)
		lease._respawnCancel = nil
	end
end

local function fireReleased(lease, reason: string, info)
	lease.Released:_fire(reason, info)
	lease.Released:_disconnectAll()
	if lease._signalLive then
		lease._signalLive = false
		lease._state.liveLeaseSignals -= 1
	end
end

-- Ends `lease` with `reason`. When it is the holder, the camera is restored
-- synchronously, then Released fires, then Changed (unless a handler already
-- changed the holder, in which case that newer Changed stands).
local function endLease(lease, reason: string): boolean
	if lease._ended then
		return false
	end
	lease._ended = true
	lease.endReason = reason
	local info = {
		restore = "none",
		subject = nil,
		respawnWait = 0,
		respawnWaitExpired = lease._respawnWaitExpired == true,
	}
	if lease._respawnWaitStart ~= nil then
		local okNow, now = pcall(lease._state.adapter.now)
		info.respawnWait = if okNow then math.max(0, now - lease._respawnWaitStart) else 0
	end
	teardownLease(lease)
	lease.releaseInfo = info
	local s = state
	if lease._state ~= s then
		-- belongs to a reset module: nothing to restore here
		fireReleased(lease, reason, info)
		return true
	end
	local wasHolder = s.holder == lease
	local versionAfter = s.version
	if reason == "preempted" and not wasHolder then
		info.restore = "carried_over"
	end
	if wasHolder then
		s.holder = nil
		s.holderToken = nil
		s.version += 1
		versionAfter = s.version
		local snap = s.snapshot
		s.snapshot = nil
		if snap then
			local job = restoreNow(snap, lease.owner, reason)
			info.restore = if job.applied and job.subjectDone then "done" else "pending"
			info.subject = job.subjectStatus
		end
	end
	fireReleased(lease, reason, info)
	if wasHolder and state == s and s.version == versionAfter then
		CameraLease.Changed:_fire(nil, reason)
	end
	return true
end

-- True when ending now would leave CameraSubject pending (the snapshot needs
-- the local Humanoid and there is none yet).
local function subjectWouldWait(s): boolean
	local snap = s.snapshot
	if snap == nil then
		return false
	end
	local ok = resolveSubject(s.adapter, snap)
	return not ok
end

-- The "respawn" trigger (CharacterAdded, or CurrentCamera replaced). Ends the
-- lease at once unless the restore would have to leave the subject pending;
-- then it waits on render steps for the new Humanoid, at most
-- CameraLease.respawnHumanoidWait seconds. Never yields.
local function onRespawnTrigger(lease)
	if lease._ended or lease._respawnWaitStart ~= nil then
		return -- already ending, or already waiting (a second respawn: the wait reads the newest character)
	end
	local s = state
	if lease._state ~= s or s.holder ~= lease or not subjectWouldWait(s) then
		endLease(lease, "respawn")
		return
	end
	local adapter = s.adapter
	local okNow, start = pcall(adapter.now)
	lease._respawnWaitStart = if okNow then start else 0
	local function tick()
		lease._respawnCancel = nil
		if lease._ended or state ~= s then
			return
		end
		if not subjectWouldWait(s) then
			endLease(lease, "respawn")
			return
		end
		local okT, now = pcall(adapter.now)
		if not okT or now - lease._respawnWaitStart >= CameraLease.respawnHumanoidWait then
			lease._respawnWaitExpired = true
			warnf("respawn: no Humanoid on the new character after %ss; ending the lease, the subject restore stays pending",
				tostring(CameraLease.respawnHumanoidWait))
			endLease(lease, "respawn")
			return
		end
		local okB, cancel = pcall(adapter.onNextRender, tick)
		if okB then
			lease._respawnCancel = cancel
		else
			endLease(lease, "respawn")
		end
	end
	local okB, cancel = pcall(adapter.onNextRender, tick)
	if okB then
		lease._respawnCancel = cancel
	else
		warnf("could not wait for the new Humanoid: %s", tostring(cancel))
		endLease(lease, "respawn")
	end
end

function Lease:isActive(): boolean
	return not self._ended and self._state == state and state.holderToken == self._token
end

local function writable(self): boolean
	return self:isActive()
end

function Lease:_write(prop: string, value): boolean
	if not writable(self) then
		return false
	end
	local cam = state.adapter.getCamera()
	if cam == nil then
		return false
	end
	return setProp(cam, prop, value)
end

function Lease:setCFrame(cf): boolean
	return self:_write("CFrame", cf)
end

function Lease:setSubject(inst): boolean
	return self:_write("CameraSubject", inst)
end

function Lease:setType(cameraType): boolean
	return self:_write("CameraType", cameraType)
end

function Lease:setFov(n): boolean
	if not validFov(n) then
		return false
	end
	return self:_write("FieldOfView", n)
end

-- reason: nil or "released" -> "released"; "skipped" -> "skipped".
-- Any other value still releases (never leaves the camera held), as "released".
function Lease:release(reason: string?): boolean
	local r = reason or "released"
	if not MANUAL_REASONS[r] then
		warnf("release reason %q is not 'released' or 'skipped'; using 'released'", tostring(r))
		r = "released"
	end
	return endLease(self, r)
end

-- ---------------------------------------------------------------------------
-- acquire
-- ---------------------------------------------------------------------------
local function invalid(detail: string)
	return nil, "invalid", detail
end

local function validateOptions(opts)
	if type(opts) ~= "table" then
		return "options must be a table"
	end
	if type(opts.owner) ~= "string" or opts.owner == "" then
		return "owner must be a non-empty string"
	end
	if not isFiniteNumber(opts.priority) then
		return "priority must be a finite number"
	end
	if opts.timeout ~= nil and not (isFiniteNumber(opts.timeout) and opts.timeout > 0) then
		return "timeout must be a finite number > 0"
	end
	if opts.fov ~= nil and not validFov(opts.fov) then
		return "fov must be a finite number in [1, 120]"
	end
	local triggers = {}
	if opts.releaseOn ~= nil then
		if type(opts.releaseOn) ~= "table" then
			return "releaseOn must be an array"
		end
		for _, t in opts.releaseOn do
			if not VALID_TRIGGERS[t] then
				return "unknown releaseOn trigger: " .. tostring(t)
			end
			triggers[t] = true
		end
	end
	if triggers.guiClosed then
		if opts.guiObject == nil then
			return "guiObject is required with releaseOn 'guiClosed'"
		end
	end
	return nil, triggers
end

function CameraLease.acquire(opts)
	if state.destroyed then
		return nil, "destroyed"
	end
	local bad, triggers = validateOptions(opts)
	if bad then
		return invalid(bad)
	end
	local adapter = getAdapter()
	if adapter == nil then
		return nil, "no_adapter"
	end
	local s = state
	local old = s.holder

	if old ~= nil then
		if old.owner == opts.owner then
			return old, "already_held" -- rule 6: no second snapshot
		end
		if opts.priority <= old.priority then
			return nil, "busy" -- ties: the current holder keeps it
		end
	end

	-- Phase 1: everything that calls the adapter, with NO module state changed.
	-- Any adapter error rolls back what was connected and leaves the previous
	-- holder (if any) untouched: acquire returns nil, "adapter_error", detail.
	s.nextToken += 1
	local lease = setmetatable({
		owner = opts.owner,
		priority = opts.priority,
		since = 0,
		Released = newSignal(),
		endReason = nil,
		_token = s.nextToken,
		_state = s,
		_ended = false,
		_conns = {},
		_cancelTimer = nil,
		_signalLive = false,
		_respawnCancel = nil, -- cancels the respawn trigger's Humanoid wait
		_respawnWaitStart = nil,
		_respawnWaitExpired = false,
		releaseInfo = nil,
	}, Lease)

	local refusal, cam, snapshot
	local okSetup, setupErr = pcall(function()
		if triggers.guiClosed and not adapter.isGuiOpen(opts.guiObject) then
			refusal = "guiObject is already closed"
			return
		end
		cam = adapter.getCamera()
		if cam == nil then
			return
		end
		if old == nil then
			-- a restore still pending holds the ORIGINAL state: never snapshot
			-- the live camera then, it may still show the last cutscene
			local job = s.restoreJob
			snapshot = if job then job.snap else takeSnapshot(adapter, cam)
		end
		lease.since = adapter.now()
		if triggers.respawn then
			table.insert(lease._conns, adapter.connectRespawn(function()
				onRespawnTrigger(lease)
			end))
			table.insert(lease._conns, adapter.connectCameraChanged(function()
				onRespawnTrigger(lease)
			end))
		end
		if triggers.guiClosed then
			table.insert(lease._conns, adapter.connectGuiClosed(opts.guiObject, function()
				endLease(lease, "guiClosed")
			end))
		end
		if opts.timeout ~= nil then
			lease._cancelTimer = adapter.delay(opts.timeout, function()
				-- checked again here: a cancel that loses a race must not end a newer lease
				if not lease._ended then
					endLease(lease, "timeout")
				end
			end)
		end
	end)
	if not okSetup or refusal ~= nil or cam == nil or lease._ended then
		lease._ended = true
		lease.endReason = "not_acquired"
		teardownLease(lease)
		lease.Released:_disconnectAll()
		if not okSetup then
			warnf("acquire rolled back after an adapter error: %s", tostring(setupErr))
			return nil, "adapter_error", tostring(setupErr)
		elseif refusal ~= nil then
			return invalid(refusal)
		elseif cam == nil then
			return nil, "no_camera"
		end
		return nil, "adapter_error", "a release trigger fired while acquiring"
	end

	-- Phase 2: commit (no adapter call that can throw; writes are wrapped).
	local superseded = nil
	if old == nil then
		superseded = stopJob()
		s.snapshot = snapshot
	end
	lease._signalLive = true
	s.liveLeaseSignals += 1
	s.holder = lease
	s.holderToken = lease._token
	s.version += 1
	local myVersion = s.version
	if opts.fov ~= nil then
		setProp(cam, "FieldOfView", opts.fov)
	end

	-- the preempted holder ends without a restore: the snapshot carries over
	if old ~= nil then
		endLease(old, "preempted")
	end
	if state == s and s.version == myVersion then
		CameraLease.Changed:_fire(currentInfo(), "acquired")
	end
	-- after the commit, so a handler that acquires sees a consistent module
	settle(superseded, "superseded")
	return lease, nil
end

function CameraLease.current(): Info?
	return currentInfo()
end

-- Tears the module down: ends the holder with "destroyed" (restoring the
-- camera) and refuses later acquires.
function CameraLease.destroy()
	if state.holder then
		endLease(state.holder, "destroyed")
	end
	state.destroyed = true
end

-- Sets the engine adapter. Refused while a lease is held.
function CameraLease.setAdapter(adapter)
	checkAdapter(adapter)
	if state.holder ~= nil then
		error("CameraLease.setAdapter: a lease is held", 2)
	end
	state.adapter = adapter
end

-- Test hook: ends any holder with "destroyed", cancels the pending re-assert,
-- disconnects Changed handlers and starts a fresh singleton on `adapter`.
function CameraLease._resetForTests(adapter)
	if adapter ~= nil then
		checkAdapter(adapter)
	end
	if state.holder then
		endLease(state.holder, "destroyed")
	end
	settle(stopJob(), "reset")
	CameraLease.Changed:_disconnectAll()
	CameraLease.RestoreSettled:_disconnectAll()
	state = freshState(adapter)
end

-- Test hook: counts of the module's own live objects.
function CameraLease._debugCounts()
	return {
		changedHandlers = CameraLease.Changed:_count(),
		liveLeaseSignals = state.liveLeaseSignals,
		reassertPending = state.reassertCancel ~= nil,
		restorePending = state.restoreJob ~= nil,
		holder = state.holder ~= nil,
		snapshot = state.snapshot ~= nil,
	}
end

state = freshState(nil)

return CameraLease
