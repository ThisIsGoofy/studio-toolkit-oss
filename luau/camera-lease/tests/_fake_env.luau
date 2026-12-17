--!nonstrict
-- A RunnerCore env on top of the fake engine (offline stand-in for Play mode).
local Fake = require("./_fake")

local FakeEnv = {}

function FakeEnv.new(engine, opts)
	opts = opts or {}
	local lines = {}
	local env = {}
	env.lines = lines
	env.scriptable = "Scriptable"
	function env.readCamera()
		local s = engine:read()
		return { type = s.type, subject = s.subject, fov = s.fov, cframe = s.cframe }
	end
	function env.cframeEq(a, b)
		return a ~= nil and b ~= nil and (a == b or (a.tag ~= nil and a.tag == b.tag))
	end
	function env.humanoid()
		return engine.humanoid
	end
	function env.isAlive(inst)
		return engine.adapter.isAlive(inst)
	end
	function env.makeCFrame(i)
		return { tag = "kit-cframe-" .. tostring(i) }
	end
	function env.makeFocus(name)
		return Fake.newInstance("Part", name)
	end
	function env.waitFrames(n)
		for _ = 1, n do
			engine:advance(1 / 60)
			engine:step()
		end
	end
	function env.waitSeconds(s)
		local frames = math.max(1, math.ceil(s * 60))
		env.waitFrames(frames)
	end
	function env.now()
		return engine.clock
	end
	function env.newGui(name)
		return engine:newGui(name)
	end
	function env.closeGui(gui, how)
		if how == "disable" then
			gui:setEnabled(false)
		else
			gui:remove()
		end
	end
	-- mode nil: one respawn, returns once the new character has its Humanoid
	-- (like the Play-mode env). "double": two respawns back to back. "slow":
	-- the Humanoid is withheld for `seconds`; returns at CharacterAdded.
	-- opts.humanoidDelayFrames (default 0) models the measured late Humanoid;
	-- opts.slowIgnored: the "slow" fixture fails to withhold the Humanoid.
	function env.requestRespawn(mode, seconds)
		if opts.respawnFails then
			return false, {}
		end
		local delayFrames = opts.humanoidDelayFrames
		local function one()
			if mode == "slow" and not opts.slowIgnored then
				engine:respawn({ humanoidDelaySeconds = seconds or 2 })
			elseif delayFrames and delayFrames > 0 then
				engine:respawn({ humanoidDelayFrames = delayFrames })
			else
				engine:respawn()
			end
		end
		one()
		if mode == "double" then
			one()
		end
		if mode == "slow" then
			return true, { gap = engine.humanoid == nil }
		end
		local guard = 0
		while engine.humanoid == nil and guard < 600 do
			env.waitFrames(1)
			guard += 1
		end
		return engine.humanoid ~= nil, { gap = false }
	end
	function env.clearCharacter()
		if opts.clearFails then
			return false
		end
		engine:clearCharacter()
		return true
	end
	-- a plain camera script (not a lease) bound after the camera scripts and
	-- the lease's re-assert; returns stop()
	function env.startWriter(values)
		return engine:addHook(engine.CAMERA_PRIORITY + 2, function()
			local cam = engine.camera
			if values.type ~= nil then
				cam.CameraType = values.type
			end
			if values.cframe ~= nil then
				cam.CFrame = values.cframe
			end
			if values.fov ~= nil then
				cam.FieldOfView = values.fov
			end
		end)
	end
	function env.resetCamera(st)
		local cam = engine.camera
		cam.CameraType = st.type
		cam.FieldOfView = st.fov
		if st.subject ~= nil then
			cam.CameraSubject = st.subject
		end
	end
	function env.replaceCamera()
		engine:replaceCamera()
	end
	function env.describe(v)
		if type(v) == "table" and v.Name then
			return v.ClassName .. ":" .. v.Name
		end
		return tostring(v)
	end
	function env.emit(line)
		table.insert(lines, line)
	end
	return env
end

return FakeEnv
