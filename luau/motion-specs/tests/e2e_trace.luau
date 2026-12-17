--!nonstrict
--[[
End-to-end offline run: Motion plays compiled tokens through a simulated tween
engine while the real TweenTrace recorder samples every frame, then prints
the dumps as TTRACE chunk lines (stdout). The Python test feeds that output
to `tig-motion conform`.

	lune run tests/e2e_trace.luau <MotionTokens.luau> [fault] [scheduler]

fault: "none" (default) or "late" (the simulated engine starts every tween
60 ms late). scheduler: "off" (default) or "on": the engine adapter gets a
`schedule` function, so Motion starts chained steps (a later step on the same
property) when their time comes instead of playing them at once with a
DelayTime. This engine has no Tween Conflict rule, so "off" is correct for
it; "on" measures the frame-quantized start of the scheduled path (this
engine starts natively delayed tweens at their exact time, between frames). Nothing here is Roblox: the engine below is a stand-in with its
own easing formulas; UDim2 offsets are whole numbers in Lune's UDim2 (it
truncates), so pixel quantisation is exercised too.
]]
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local process = require("@lune/process")
local roblox = require("@lune/roblox")

local Motion = require("../src/Motion")
local TweenTrace = require("../../tweentrace/src/TweenTrace")

local tokensPath = process.args[1]
assert(tokensPath, "usage: lune run tests/e2e_trace.luau <MotionTokens.luau> [fault]")
local fault = process.args[2] or "none"
local useScheduler = process.args[3] == "on"
local tokens = luau.load(fs.readFile(tokensPath), { debugName = "MotionTokens" })()

local DT = { UDim2 = roblox.UDim2, UDim = roblox.UDim, Color3 = roblox.Color3, Vector2 = roblox.Vector2 }

-- ------------------------------------------------------------ simulated engine
local now = 50.0
local function clock()
	return now
end

local function easeIn(style, t)
	if style == "Linear" then
		return t
	elseif style == "Quad" then
		return t * t
	elseif style == "Cubic" then
		return t * t * t
	elseif style == "Sine" then
		return 1 - math.cos(t * math.pi / 2)
	elseif style == "Back" then
		local s = 1.70158
		return t * t * ((s + 1) * t - s)
	end
	error("e2e engine: no easing " .. tostring(style))
end

local function ease(t, style, dir)
	t = math.clamp(t, 0, 1)
	if dir == "In" then
		return easeIn(style, t)
	elseif dir == "Out" then
		return 1 - easeIn(style, 1 - t)
	end
	if t < 0.5 then
		return easeIn(style, 2 * t) / 2
	end
	return 1 - easeIn(style, 2 - 2 * t) / 2
end

local live = {}
local timers = {}
local engine = {}
engine.tweenInfo = nil -- plain fields
-- Motion's scheduler for chained steps (task.delay in Roblox): a callback runs
-- on the first frame at or after its time, before the frame's tween updates
-- (the later of the two orders for a chained step: it then waits for the
-- earlier step's Completed in the same frame)
local function schedule(seconds, fn)
	local t = { at = now + seconds, fn = fn }
	table.insert(timers, t)
	return function()
		t.fn = nil
	end
end
engine.schedule = if useScheduler then schedule else nil
local function runTimers()
	for _, t in table.clone(timers) do
		if now >= t.at then
			table.remove(timers, table.find(timers, t))
			if t.fn then
				t.fn()
			end
		end
	end
end
engine.create = function(instance, info, goals)
	local listeners = {}
	local tw = { instance = instance, info = info, goals = goals, state = "idle" }
	tw.Completed = {
		Connect = function(_, fn)
			table.insert(listeners, fn)
			return { Disconnect = function() end }
		end,
	}
	function tw:Play()
		self.state = "waiting"
		self.startAt = now + info.DelayTime + (if fault == "late" then 0.06 else 0)
		table.insert(live, self)
	end
	function tw:Cancel()
		self.state = "cancelled"
	end
	function tw:_step()
		if self.state ~= "waiting" and self.state ~= "running" then
			return
		end
		if now < self.startAt then
			return
		end
		if self.state == "waiting" then
			self.state = "running"
			self.initial = {}
			for prop in goals do
				self.initial[prop] = instance[prop]
			end
		end
		local a = math.clamp((now - self.startAt) / info.Time, 0, 1)
		local w = ease(a, info.EasingStyle, info.EasingDirection)
		for prop, goal in goals do
			local from = self.initial[prop]
			if type(goal) == "number" then
				instance[prop] = from + (goal - from) * w
			else
				local fc = Motion.components("udim2", from)
				local gc = Motion.components("udim2", goal)
				local c = {}
				for i = 1, 4 do
					c[i] = fc[i] + (gc[i] - fc[i]) * w
				end
				instance[prop] = Motion.toValue(DT, "udim2", c)
			end
		end
		if a >= 1 then
			self.state = "done"
			for _, fn in listeners do
				fn("Completed")
			end
		end
	end
	return tw
end

-- ------------------------------------------------------------ fake GUI
local function newInstance(name, props)
	local inst = { Name = name, LayoutOrder = 0, _children = {} }
	for k, v in props do
		inst[k] = v
	end
	function inst:GetChildren()
		return table.clone(self._children)
	end
	function inst:IsA(c)
		return c == "GuiObject"
	end
	return inst
end

local function recorderAdapter()
	local bound = nil
	return {
		eventName = "e2e-fake-frame",
		read = function(inst, prop)
			local v = inst[prop]
			if v == nil then
				error("no property " .. prop)
			end
			return v
		end,
		parentOf = function()
			return nil
		end,
		isGone = function()
			return nil
		end,
		bind = function(fn)
			bound = fn
			return function()
				bound = nil
			end
		end,
		describe = function(inst)
			return inst.Name
		end,
		frame = function(dt)
			if bound then
				bound(dt)
			end
		end,
	}
end

-- The offset rounding rule of this engine stand-in (Lune's UDim2), probed the
-- way a runner would: write fractional offsets, read them back. It goes in the
-- dump's meta.offset_probe, which conform uses as the declared rule.
local function probeRounding()
	local u = roblox.UDim2.new(0, 10.6, 0, -10.6)
	local a, b = u.X.Offset, u.Y.Offset
	local h = roblox.UDim2.new(0, 10.5, 0, -10.5)
	local c, d = h.X.Offset, h.Y.Offset
	if a == 10 and b == -10 then
		return "trunc"
	elseif a == 10 and b == -11 then
		return "floor"
	elseif a == 11 and b == -10 and c == 11 then
		return "ceil"
	elseif a == 11 and b == -11 then
		if c == 11 and d == -11 then
			return "round_half_away"
		elseif c == 10 and d == -10 then
			return "round_half_even"
		end
		return "round"
	end
	return nil
end
local ROUNDING = probeRounding()

-- runs one motion on `target` (tracking `tracked` with `props`), 60 fps
local function session(run, motionName, root, tracked, props)
	live = {}
	timers = {}
	local adapter = recorderAdapter()
	local rec = TweenTrace.new({
		clock = clock,
		adapter = adapter,
		run = run,
		meta = { device_class = "desktop-studio", is_studio = true, scenario = "e2e." .. run, group = "e2e", offset_probe = { mode = ROUNDING } },
	})
	rec:track(tracked, props, tracked.Name)
	rec:start()
	local motion = Motion.new(tokens, engine, { datatypes = DT })
	local dt = 1 / 60
	for _ = 1, 6 do
		now += dt
		adapter.frame(dt)
	end
	now += 0.004 -- play between two frames
	motion:play(motionName, root, { trace = rec })
	for _ = 1, 40 do
		now += dt - (if _ == 1 then 0.004 else 0)
		runTimers()
		for _, tw in table.clone(live) do
			tw:_step()
		end
		adapter.frame(dt)
	end
	rec:stop()
	for _, line in TweenTrace.encode(rec:dump()) do
		print("e2e  " .. line)
	end
end

local U = roblox.UDim2.new
local panel = newInstance("Panel", { Size = U(1, 0, 1, 0), BackgroundTransparency = 0 })
session("e2e-panel", "panel.open", panel, panel, { "Size", "BackgroundTransparency" })
local button = newInstance("Button", { Size = U(0, 120, 0, 40) })
session("e2e-button", "button.press", button, button, { "Size" })
local toast = newInstance("Toast", { Position = U(0.5, 0, 1, 80), BackgroundTransparency = 1 })
session("e2e-toast", "toast.in", toast, toast, { "Position", "BackgroundTransparency" })
local list = newInstance("List", {})
for i = 3, 1, -1 do -- added in reverse: the stagger order must come from LayoutOrder
	table.insert(list._children, newInstance("Item" .. i, { LayoutOrder = i, Position = U(0, 30, 0, 40 * i), BackgroundTransparency = 0 }))
end
session("e2e-list", "list.items_in", list, list._children[2], { "Position", "BackgroundTransparency" }) -- Item2: stagger rank 1
