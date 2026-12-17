--!nonstrict
--[[
Fake engine for the offline tests: a camera that logs every write, a fake
clock with timers, render steps with priorities, a character with a Humanoid,
GUIs that can be disabled or removed, and a count of live connections.

	local engine = Fake.new()
	CameraLease._resetForTests(engine.adapter)
	engine:advance(seconds)    -- fake clock + due timers
	engine:step()              -- one render step: bindings by priority
	engine:respawn()           -- old Humanoid destroyed, new one, CharacterAdded
	engine:respawn({ humanoidDelayFrames = 1 })   -- the Humanoid arrives on a later render step
	engine:respawn({ humanoidDelaySeconds = 2 })  -- ... or after some seconds (fake clock)
	engine:respawn({ keepOldAlive = true })       -- old character still in the DataModel at CharacterAdded
	engine:clearCharacter()    -- Character = nil, old character and Humanoid removed
	engine:replaceCamera()     -- new camera instance, CurrentCamera changed
	engine:liveConnections()   -- connections the adapter handed out and are still connected

Measured real-engine respawn (Studio 0.751, session e6286356, kit 0.2.0): the
old Humanoid is out of the DataModel when CharacterAdded fires on the client,
the new character's Humanoid is NOT there yet, and the default camera scripts
point CameraSubject at the new Humanoid on a later frame. `humanoidDelayFrames`
models the late Humanoid; Fake.new({ defaultCameraAdopts = true }) adds a
camera-script hook (RenderPriority.Camera) that adopts a newly arrived Humanoid
one render step after it appears, only while CameraType is not Scriptable.
]]

local Fake = {}

local CAMERA_PRIORITY = 200 -- mirrors Enum.RenderPriority.Camera

local function newInstance(className: string, name: string)
	local inst = { ClassName = className, Name = name, _alive = true }
	function inst:Destroy()
		self._alive = false
	end
	return inst
end
Fake.newInstance = newInstance

local function newCamera(engine, id: number)
	local data = {
		CameraType = "Custom",
		CameraSubject = engine.humanoid,
		FieldOfView = 70,
		CFrame = { tag = "default-cframe-" .. id },
	}
	local cam = { _data = data, _id = id, writes = {}, writeLog = {} }
	setmetatable(cam, {
		__index = function(_, k)
			return data[k]
		end,
		__newindex = function(_, k, v)
			if data[k] == nil and k ~= "CameraSubject" and k ~= "CFrame" then
				error("fake camera: unknown property " .. tostring(k))
			end
			if k == "FieldOfView" and (type(v) ~= "number" or v ~= v) then
				error("fake camera: bad FieldOfView")
			end
			data[k] = v
			cam.writes[k] = (cam.writes[k] or 0) + 1
			table.insert(cam.writeLog, { k, v, engine.frame })
		end,
	})
	return cam
end

local function newRawSignal(engine)
	local sig = { handlers = {} }
	function sig:Connect(fn)
		local conn = { Connected = true }
		local entry = { fn = fn, conn = conn }
		table.insert(sig.handlers, entry)
		engine._live += 1
		function conn:Disconnect()
			if conn.Connected then
				conn.Connected = false
				engine._live -= 1
				local i = table.find(sig.handlers, entry)
				if i then
					table.remove(sig.handlers, i)
				end
			end
		end
		return conn
	end
	function sig:Fire(...)
		for _, e in table.clone(sig.handlers) do
			if e.conn.Connected then
				e.fn(...)
			end
		end
	end
	return sig
end

function Fake.new(opts)
	opts = opts or {}
	local engine = {
		clock = 0,
		frame = 0,
		timers = {},
		bindings = {},
		hooks = {}, -- simulated scripts at given priorities: {priority, fn}
		_live = 0,
		_bindingsLive = 0,
		_timersLive = 0,
		ignoreTimerCancel = opts.ignoreTimerCancel or false,
		warnings = {},
		cameraCount = 0,
	}
	engine.character = newInstance("Model", "Character1")
	engine.humanoid = newInstance("Humanoid", "Humanoid1")
	engine.respawnCount = 0
	engine.cameraChanged = newRawSignal(engine)
	engine.characterAdded = newRawSignal(engine)

	engine.cameraCount += 1
	engine.camera = newCamera(engine, engine.cameraCount)

	function engine:replaceCamera()
		self.cameraCount += 1
		self.camera = newCamera(self, self.cameraCount)
		self.cameraChanged:Fire(self.camera)
		return self.camera
	end

	-- the Humanoid that arrives later (humanoidDelayFrames / humanoidDelaySeconds)
	engine.pendingHumanoid = nil
	engine.adoptAtFrame = nil -- default camera scripts adopt the new Humanoid at this frame

	local function deliverHumanoid(h, character)
		if engine.character == character and engine.humanoid == nil then
			engine.humanoid = h
			engine.humanoidArrivals = (engine.humanoidArrivals or 0) + 1
			engine.adoptAtFrame = engine.frame + 1
		end
	end

	-- opts: true (legacy: Humanoid set right after CharacterAdded fires), or a
	-- table { humanoidDelayFrames = n } / { humanoidDelaySeconds = s }.
	function engine:respawn(opts)
		local humanoidLater = opts == true
		opts = if type(opts) == "table" then opts else {}
		-- keepOldAlive: the old character leaves the DataModel only later (another
		-- replication order); the caller destroys engine.oldHumanoid itself
		self.oldHumanoid, self.oldCharacter = self.humanoid, self.character
		if not opts.keepOldAlive then
			if self.humanoid then
				self.humanoid:Destroy()
			end
			if self.character then
				self.character:Destroy()
			end
		end
		self.respawnCount += 1
		local character = newInstance("Model", "Character" .. (self.respawnCount + 1))
		self.character = character
		self.humanoid = nil
		self.pendingHumanoid = nil
		local h = newInstance("Humanoid", "Humanoid" .. (self.respawnCount + 1))
		local delayed = opts.humanoidDelayFrames ~= nil or opts.humanoidDelaySeconds ~= nil
		if not humanoidLater and not delayed then
			self.humanoid = h
			self.adoptAtFrame = self.frame + 1
		end
		if opts.humanoidDelayFrames ~= nil then
			self.pendingHumanoid = { humanoid = h, character = character, atFrame = self.frame + opts.humanoidDelayFrames }
		elseif opts.humanoidDelaySeconds ~= nil then
			table.insert(self.timers, {
				at = self.clock + opts.humanoidDelaySeconds,
				fn = function()
					deliverHumanoid(h, character)
				end,
			})
			self._timersLive += 1
		end
		self.characterAdded:Fire(self.character)
		if humanoidLater then
			self.humanoid = h -- arrives after CharacterAdded, like a streamed character
			self.adoptAtFrame = self.frame + 1
		end
		return h
	end

	-- Player.Character = nil: the old character and its Humanoid leave the DataModel.
	function engine:clearCharacter()
		if self.humanoid then
			self.humanoid:Destroy()
		end
		if self.character then
			self.character:Destroy()
		end
		self.humanoid = nil
		self.character = nil
		self.pendingHumanoid = nil
	end

	function engine:newGui(name: string?)
		local gui = newInstance("ScreenGui", name or "TestGui")
		gui.Enabled = true
		gui._enabledSig = newRawSignal(engine)
		gui._removedSig = newRawSignal(engine)
		function gui:setEnabled(v: boolean)
			self.Enabled = v
			self._enabledSig:Fire()
		end
		function gui:remove()
			self._alive = false
			self._removedSig:Fire()
		end
		return gui
	end

	function engine:advance(dt: number)
		local target = self.clock + dt
		while true do
			-- earliest due timer
			local best, bestIdx = nil, nil
			for i, t in self.timers do
				if t.at <= target and (best == nil or t.at < best.at) then
					best, bestIdx = t, i
				end
			end
			if best == nil then
				break
			end
			table.remove(self.timers, bestIdx)
			self._timersLive -= 1
			self.clock = math.max(self.clock, best.at)
			best.fn()
		end
		self.clock = target
	end

	-- one render step: hooks and bindings, by priority (hooks first on ties)
	function engine:step()
		self.frame += 1
		-- replication lands before the frame renders
		local p = self.pendingHumanoid
		if p and self.frame >= p.atFrame then
			self.pendingHumanoid = nil
			deliverHumanoid(p.humanoid, p.character)
		end
		local list = {}
		for _, h in self.hooks do
			table.insert(list, { p = h.priority, fn = h.fn, order = 0 })
		end
		for name, b in self.bindings do
			table.insert(list, { p = b.priority, fn = b.fn, order = 1, name = name })
		end
		table.sort(list, function(a, b)
			if a.p ~= b.p then
				return a.p < b.p
			end
			return a.order < b.order
		end)
		for _, item in list do
			if item.name == nil or self.bindings[item.name] then
				item.fn()
			end
		end
	end

	-- returns remove()
	function engine:addHook(priority: number, fn)
		local h = { priority = priority, fn = fn }
		table.insert(self.hooks, h)
		return function()
			local i = table.find(self.hooks, h)
			if i then
				table.remove(self.hooks, i)
			end
		end
	end

	function engine:liveConnections(): number
		return self._live
	end

	function engine:liveBindings(): number
		return self._bindingsLive
	end

	function engine:liveTimers(): number
		return self._timersLive
	end

	local bindCounter = 0
	local adapter = {}
	function adapter.getCamera()
		return engine.camera
	end
	function adapter.connectCameraChanged(fn)
		return engine.cameraChanged:Connect(fn)
	end
	function adapter.connectRespawn(fn)
		return engine.characterAdded:Connect(fn)
	end
	function adapter.connectGuiClosed(gui, fn)
		local a = gui._enabledSig:Connect(function()
			if not gui.Enabled then
				fn("disabled")
			end
		end)
		local b = gui._removedSig:Connect(function()
			fn("removed")
		end)
		return {
			Disconnect = function()
				a:Disconnect()
				b:Disconnect()
			end,
		}
	end
	function adapter.isGuiOpen(gui)
		return gui._alive and gui.Enabled
	end
	function adapter.isAlive(inst)
		return type(inst) == "table" and inst._alive == true
	end
	function adapter.getHumanoid()
		return engine.humanoid
	end
	function adapter.isScriptable(t)
		return t == "Scriptable"
	end
	function adapter.onNextRender(fn)
		bindCounter += 1
		local name = "reassert" .. bindCounter
		local done = false
		engine._bindingsLive += 1
		engine.bindings[name] = {
			priority = CAMERA_PRIORITY + 1,
			fn = function()
				if done then
					return
				end
				done = true
				engine.bindings[name] = nil
				engine._bindingsLive -= 1
				fn()
			end,
		}
		return function()
			if not done then
				done = true
				engine.bindings[name] = nil
				engine._bindingsLive -= 1
			end
		end
	end
	function adapter.delay(seconds, fn)
		local timer = { at = engine.clock + seconds, fn = fn }
		table.insert(engine.timers, timer)
		engine._timersLive += 1
		return function()
			if engine.ignoreTimerCancel then
				return -- simulates a cancel that loses the race with the timer
			end
			local i = table.find(engine.timers, timer)
			if i then
				table.remove(engine.timers, i)
				engine._timersLive -= 1
			end
		end
	end
	function adapter.now()
		return engine.clock
	end
	function adapter.warn(msg)
		table.insert(engine.warnings, msg)
	end
	engine.adapter = adapter
	engine.CAMERA_PRIORITY = CAMERA_PRIORITY

	-- the default camera scripts: adopt a newly arrived Humanoid on a later frame
	if opts.defaultCameraAdopts then
		engine:addHook(CAMERA_PRIORITY, function()
			local at = engine.adoptAtFrame
			if at ~= nil and engine.frame >= at and engine.humanoid ~= nil then
				engine.adoptAtFrame = nil
				if engine.camera.CameraType ~= "Scriptable" then
					engine.camera.CameraSubject = engine.humanoid
				end
			end
		end)
	end

	-- current camera state, for comparisons
	function engine:read()
		local c = self.camera
		return { type = c.CameraType, subject = c.CameraSubject, fov = c.FieldOfView, cframe = c.CFrame }
	end

	return engine
end

return Fake
