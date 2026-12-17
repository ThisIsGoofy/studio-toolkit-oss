--!nonstrict
--[[
A simulated tween engine and kit env for the kit's offline tests
(tests/test_kit_core.luau). Nothing here is Roblox: it is a stand-in whose
behaviour can be switched to each answer the Studio run might give, so the
tests show that RunnerCore reports every one of them.

	local Fakes = require("./test_kit_fakes")
	local env, engine = Fakes.env({ startValue = "delay_end", conflict = true })

opts:
  startValue        "delay_end" (default, measured) | "play": when a delayed
                    tween reads its start value
  conflict          true (default): a tween cancels the other PLAYING tweens
                    on the same instance property
  conflictAt        "play" (default, measured): the conflict comes from the
                    tween's Play(), also for a DELAYED tween (so a delayed
                    step 2 cancels a running step 1 at once): it is applied
                    on the engine's next update after Play(), before tweens
                    move (Studio: a watcher connected right after play()
                    still saw step 1's Cancelled event);
                    "start": applied when the tween starts playing (at delay
                    end), the order the offline tests used to assume
  conflictDelayed   false (default): also cancel tweens still in their delay
  eventOnConflict   true (default): Completed fires (Cancelled) for a tween
                    cancelled by a conflict
  startFirst        false (default): in one frame, tweens that reach their end
                    finish before delayed tweens start; true: delayed tweens
                    start first (so a chained step that starts on the frame
                    the previous step ends cancels it)
  deferEvents       true (default): Completed handlers run deferred (Roblox's
                    deferred signal behaviour): queued, then run at the next
                    frame boundary or after the frame's tween updates, never
                    inside Play()/Cancel(); false: they run at once
  timers            "first" (default) | "last": where, in a frame, the
                    adapter's schedule() callbacks run (task.delay in
                    Roblox): before or after the tweens are updated
  dt                frame time (default 1/60)

Measured in Studio 0.751 (session d784fb8e): conflict at Play() for delayed
tweens, start value read at delay end, Tween Conflict cancels the older tween
(PlaybackState Cancelled, Completed fires Cancelled). The defaults follow it.
  waitLag           seconds added to every waitSeconds (a slow frame)
  engineVersion     string (default "fake-0")
]]
local roblox = require("@lune/roblox")
local Fake = require("./_fake")

local Fakes = {}

local function comps(v): ({ number }, string)
	local t = typeof(v)
	if t == "number" then
		return { v }, "number"
	elseif t == "UDim2" then
		return { v.X.Scale, v.X.Offset, v.Y.Scale, v.Y.Offset }, "udim2"
	elseif t == "Color3" then
		return { v.R, v.G, v.B }, "color3"
	end
	error("fake engine: cannot tween a " .. t)
end

local function build(kind: string, c: { number })
	if kind == "number" then
		return c[1]
	elseif kind == "udim2" then
		return roblox.UDim2.new(c[1], c[2], c[3], c[4])
	elseif kind == "color3" then
		return roblox.Color3.new(c[1], c[2], c[3])
	end
	error("fake engine: kind " .. kind)
end

function Fakes.env(opts)
	opts = opts or {}
	local startValue = opts.startValue or "delay_end"
	local conflict = if opts.conflict == nil then true else opts.conflict
	local conflictAt = opts.conflictAt or "play"
	assert(conflictAt == "play" or conflictAt == "start", "fake engine: conflictAt must be play or start")
	local conflictDelayed = opts.conflictDelayed == true
	local timersAt = opts.timers or "first"
	assert(timersAt == "first" or timersAt == "last", "fake engine: timers must be first or last")
	local eventOnConflict = if opts.eventOnConflict == nil then true else opts.eventOnConflict
	local dt = opts.dt or (1 / 60)

	local deferEvents = if opts.deferEvents == nil then true else opts.deferEvents
	local engine = { now = 100.0, tweens = {}, frameFns = {}, timers = {}, conflicts = {}, lines = {}, disposed = 0, created = 0, scheduled = 0 }

	local queue = {}
	local function fire(tw, state)
		tw.PlaybackState = state
		local fns = table.clone(tw._listeners)
		if deferEvents then
			table.insert(queue, { fns = fns, state = state })
			return
		end
		for _, fn in fns do
			fn(state)
		end
	end

	local function flush()
		while #queue > 0 do
			local e = table.remove(queue, 1)
			for _, fn in e.fns do
				fn(e.state)
			end
		end
	end

	-- Tween Conflict: tw cancels the other live tweens on its instance properties
	local function applyConflict(tw)
		for prop in tw.goals do
			for _, other in engine.tweens do
				local live = other.PlaybackState == "Playing" or (conflictDelayed and other.PlaybackState == "Delayed")
				if other ~= tw and live and other.instance == tw.instance and other.goals[prop] ~= nil then
					other.PlaybackState = "Cancelled"
					if eventOnConflict then
						fire(other, "Cancelled")
					end
				end
			end
		end
	end

	local function startTween(tw)
		tw.PlaybackState = "Playing"
		tw._startT = engine.now
		tw._from = {}
		for prop, goal in tw.goals do
			local fromC = tw._playFrom[prop]
			if startValue == "delay_end" or fromC == nil then
				fromC = comps(tw.instance[prop])
			end
			local goalC, kind = comps(goal)
			tw._from[prop] = { from = fromC, goal = goalC, kind = kind }
		end
		if conflict and conflictAt == "start" then
			applyConflict(tw)
		end
	end

	local function create(instance, f, goals)
		engine.created += 1
		local tw = {
			instance = instance,
			info = f,
			goals = goals,
			PlaybackState = "Begin",
			_listeners = {},
			_playFrom = {},
		}
		tw.Completed = {
			Connect = function(_, fn)
				table.insert(tw._listeners, fn)
				return {
					Disconnect = function()
						local i = table.find(tw._listeners, fn)
						if i then
							table.remove(tw._listeners, i)
						end
					end,
				}
			end,
		}
		function tw:Play()
			for prop in self.goals do
				self._playFrom[prop] = comps(self.instance[prop])
			end
			table.insert(engine.tweens, self)
			self._played = true
			if conflict and conflictAt == "play" then
				table.insert(engine.conflicts, self)
			end
			if (f.DelayTime or 0) > 0 then
				self.PlaybackState = "Delayed"
				self._delayEnd = engine.now + f.DelayTime
			else
				startTween(self)
			end
		end
		function tw:Cancel()
			if self.PlaybackState == "Playing" or self.PlaybackState == "Delayed" then
				fire(self, "Cancelled")
			end
		end
		return tw
	end

	local function startDue()
		for _, tw in table.clone(engine.tweens) do
			if tw.PlaybackState == "Delayed" and engine.now >= tw._delayEnd then
				startTween(tw)
			end
		end
	end

	local function runTimers()
		for _, t in table.clone(engine.timers) do
			if engine.now >= t.at then
				local i = table.find(engine.timers, t)
				if i then
					table.remove(engine.timers, i)
				end
				t.fn()
			end
		end
	end

	-- the adapter's scheduler: like task.delay, a callback runs on the first
	-- frame at or after its time (frame-quantized), never earlier
	local function schedule(seconds, fn)
		engine.scheduled += 1
		local t = { at = engine.now + math.max(seconds, 0), fn = fn }
		table.insert(engine.timers, t)
		return function()
			local i = table.find(engine.timers, t)
			if i then
				table.remove(engine.timers, i)
			end
		end
	end

	local function step()
		flush() -- what scripts queued since the last frame
		engine.now += dt
		if timersAt == "first" then
			runTimers()
			flush()
		end
		-- Play() conflicts, in Play order, before any tween moves this frame
		local pendingConflicts = engine.conflicts
		engine.conflicts = {}
		for _, tw in pendingConflicts do
			if tw.PlaybackState == "Playing" or tw.PlaybackState == "Delayed" then
				applyConflict(tw)
			end
		end
		if opts.startFirst then
			startDue()
		end
		for _, tw in table.clone(engine.tweens) do
			if tw.PlaybackState == "Playing" then
				local alpha = math.clamp((engine.now - tw._startT) / tw.info.Time, 0, 1)
				for prop, e in tw._from do
					if alpha >= 1 then
						tw.instance[prop] = build(e.kind, e.goal)
					else
						local c = table.create(#e.from)
						for i = 1, #e.from do
							c[i] = e.from[i] + (e.goal[i] - e.from[i]) * alpha
						end
						tw.instance[prop] = build(e.kind, c)
					end
				end
				if alpha >= 1 then
					fire(tw, "Completed")
				end
			end
		end
		if not opts.startFirst then
			startDue()
		end
		flush()
		if timersAt == "last" then
			runTimers()
			flush()
		end
		for _, fn in table.clone(engine.frameFns) do
			fn()
		end
	end
	engine.step = step

	local env = {}
	-- no tweenInfo: the adapter gets Motion's fields. `schedule` stands in for
	-- task.delay (opts.noSchedule leaves it out: an adapter without a scheduler)
	env.adapter = { create = create, schedule = if opts.noSchedule then nil else schedule }
	env.motionEnv = { datatypes = Fake.datatypes }
	env.udim2 = function(xs, xo, ys, yo)
		return roblox.UDim2.new(xs, xo, ys, yo)
	end
	env.color3 = function(r, g, b)
		return roblox.Color3.new(r, g, b)
	end
	env.newFrame = function(name, props)
		local f = Fake.instance(name, {
			Size = roblox.UDim2.new(0, 100, 0, 100),
			BackgroundTransparency = 0,
			BackgroundColor3 = roblox.Color3.new(1, 1, 1),
		})
		for k, v in props or {} do
			f[k] = v
		end
		return f
	end
	env.dispose = function(_frame)
		engine.disposed += 1
	end
	engine.schedule = schedule
	env.plainTween = function(instance, f, goals)
		return create(instance, f, goals)
	end
	env.now = function()
		return engine.now
	end
	env.waitFrames = function(n)
		for _ = 1, n do
			step()
		end
	end
	env.waitSeconds = function(s)
		local target = engine.now + s + (opts.waitLag or 0)
		repeat
			step()
		until engine.now >= target
	end
	env.onFrame = function(fn)
		table.insert(engine.frameFns, fn)
		return function()
			local i = table.find(engine.frameFns, fn)
			if i then
				table.remove(engine.frameFns, i)
			end
		end
	end
	env.engineVersion = function()
		return opts.engineVersion or "fake-0"
	end
	env.emit = function(line)
		table.insert(engine.lines, line)
	end
	return env, engine
end

-- Splits emitted lines into { [case] = { verdict, details, info = {details} } }.
function Fakes.byCase(lines: { string })
	local out = {}
	for _, line in lines do
		local case, verdict, details = string.match(line, "^MSKIT|([%w_]+)|(%u+)|(.*)$")
		assert(case, "not a kit line: " .. line)
		local row = out[case] or { info = {} }
		out[case] = row
		if verdict == "INFO" and case ~= "_start" and case ~= "_done" then
			table.insert(row.info, details)
		else
			row.verdict = verdict
			row.details = details
		end
	end
	return out
end

return Fakes
