--!nonstrict
--[[
Motion: plays named UI motions from compiled token data (MotionTokens.luau,
written by `tig-motion compile`). Tokens compile to plain TweenInfo fields and
goals; the tween itself is made by an adapter, so any tween library can
consume the same tokens.

	local Motion = require(path.to.Motion)
	local motion = Motion.new(require(path.to.MotionTokens))     -- TweenService
	local handle = motion:play("panel.open", frame, { trace = recorder })
	handle:finished(function(state) print(state) end)            -- "completed" | "cancelled"
	handle:cancel()

Adapter contract (see README.md and adapters/SpringAdapter.example.luau):

	adapter = {
		create = function(instance, tweenInfo, goals) -> tweenLike,
		tweenInfo = function(fields) -> tweenInfo,   -- optional
		schedule = function(seconds, fn) -> cancel?, -- optional (task.delay)
	}
	tweenLike: :Play(), :Cancel(), .Completed:Connect(function(playbackState) ... end)

`fields` = { Time, EasingStyle, EasingDirection, RepeatCount, Reverses, DelayTime },
style and direction as Roblox enum NAMES (strings). Without `tweenInfo` the
adapter receives `fields` itself. `goals` = { [property] = value } with Roblox
datatypes (UDim2, UDim, Color3, Vector2 or a number).

Play-time rules:
- `from` (first step on a property only) is written to the instance when
  play() is called, before any tween starts.
- `by` steps add their offset to the value the property will have when the
  step starts: the current value (or `from`) for the first step on a
  property, the previous step's target for later ones. Resolved at play().
- Steps with target "children" play on each GuiObject child, ordered by
  LayoutOrder, then Name (byte order), then their order in GetChildren();
  child k (0-based) gets `stagger.children * k` extra delay.
- With `opts.trace` (a TweenTrace recorder), play() first calls
  `trace:mark("motion:" .. name)`, so conformance can align the timelines.
- Chained steps (a later step on the same instance and property as an
  earlier one) are NOT played at play() time with a DelayTime: in the engine
  (Studio 0.751, session d784fb8e) a delayed tween cancels the running tween
  on the same property when it is Played, so the earlier step never showed.
  Their tweens are created at play() with DelayTime 0 and Played when both
  their scheduled start has arrived (adapter.schedule, task.delay by
  default) and the earlier step on that property has ended. Every other step
  (the first on its property) keeps its DelayTime. An adapter without
  `schedule` gets the old behaviour (every tween played at once).
]]

local Motion = {}
Motion.__index = Motion

Motion.TOKENS_SCHEMA = "tig.motion-tokens/v0"
Motion.MARK_PREFIX = "motion:"
Motion.VERSION = "0.1.0" -- 0.1.0: chained steps on one property are scheduled, not delayed (Studio 0.751)

local KINDS = { number = 1, udim2 = 4, udim = 2, color3 = 3, vector2 = 2 }

-- ---------------------------------------------------------------- values

local function defaultDatatypes()
	return {
		UDim2 = (UDim2 :: any),
		UDim = (UDim :: any),
		Color3 = (Color3 :: any),
		Vector2 = (Vector2 :: any),
	}
end

local function toValue(dt, kind: string, c: { number }): any
	if kind == "number" then
		return c[1]
	elseif kind == "udim2" then
		return dt.UDim2.new(c[1], c[2], c[3], c[4])
	elseif kind == "udim" then
		return dt.UDim.new(c[1], c[2])
	elseif kind == "color3" then
		return dt.Color3.new(c[1], c[2], c[3])
	elseif kind == "vector2" then
		return dt.Vector2.new(c[1], c[2])
	end
	error("Motion: unknown value kind '" .. tostring(kind) .. "'")
end

local function components(kind: string, v: any): { number }
	if kind == "number" then
		assert(type(v) == "number", "Motion: expected a number value")
		return { v }
	elseif kind == "udim2" then
		return { v.X.Scale, v.X.Offset, v.Y.Scale, v.Y.Offset }
	elseif kind == "udim" then
		return { v.Scale, v.Offset }
	elseif kind == "color3" then
		return { v.R, v.G, v.B }
	elseif kind == "vector2" then
		return { v.X, v.Y }
	end
	error("Motion: unknown value kind '" .. tostring(kind) .. "'")
end

local function add(a: { number }, b: { number }): { number }
	local out = table.create(#a)
	for i = 1, #a do
		out[i] = a[i] + b[i]
	end
	return out
end

Motion.toValue = toValue
Motion.components = components

-- ---------------------------------------------------------------- adapter

-- The default adapter: Roblox TweenService. Created on first use, so this
-- module loads (and is testable) outside Roblox.
function Motion.tweenServiceAdapter()
	local TweenService = (game :: any):GetService("TweenService")
	return {
		name = "TweenService",
		tweenInfo = function(f)
			return TweenInfo.new(
				f.Time,
				(Enum :: any).EasingStyle[f.EasingStyle],
				(Enum :: any).EasingDirection[f.EasingDirection],
				f.RepeatCount,
				f.Reverses,
				f.DelayTime
			)
		end,
		create = function(instance, info, goals)
			return TweenService:Create(instance, info, goals)
		end,
		-- task.delay resumes on the first frame at or after `seconds`: a
		-- chained step starts up to one frame late (frame-quantized)
		schedule = function(seconds, fn)
			local live = true
			task.delay(seconds, function()
				if live then
					live = false
					fn()
				end
			end)
			return function()
				live = false
			end
		end,
	}
end

-- ---------------------------------------------------------------- handle

local Handle = {}
Handle.__index = Handle

local function newHandle(name: string, registry)
	return setmetatable({
		name = name,
		tweens = {}, -- { tween, instance, property, step, child, fields, goal, tweenInfo, chained, startAt, started }
		state = "playing",
		_pending = 0,
		_interrupted = false,
		_stopping = false,
		_callbacks = {},
		_connections = {},
		_props = {}, -- [instance] = { [property] = true }
		_rest = {}, -- [instance] = { [property] = components before this motion }
		_registry = registry,
	}, Handle)
end

function Handle:_finish(state: string)
	if self.state ~= "playing" then
		return
	end
	self.state = state
	for _, c in self._connections do
		if type(c) == "table" or type(c) == "userdata" then
			pcall(function()
				c:Disconnect()
			end)
		end
	end
	local reg = self._registry
	if reg then
		for inst in self._props do
			local set = reg[inst]
			if set then
				set[self] = nil
				if next(set) == nil then
					reg[inst] = nil
				end
			end
		end
	end
	local cbs = self._callbacks
	self._callbacks = {}
	for _, entry in cbs do
		if entry.connected then
			entry.fn(state)
		end
	end
end

-- Calls fn(state) once, when the handle ends; right away if it already has.
-- state: "completed" (every step's tween completed), "interrupted" (a step's
-- tween ended Cancelled by something other than this handle, or a newer play
-- on the same object and property superseded the handle) or "cancelled"
-- (handle:cancel()). Returns a connection with :Disconnect().
function Handle:finished(fn: (string) -> ())
	assert(type(fn) == "function", "handle:finished: expects a function")
	local entry = { fn = fn, connected = true }
	if self.state ~= "playing" then
		fn(self.state)
		entry.connected = false
	else
		table.insert(self._callbacks, entry)
	end
	return {
		Disconnect = function()
			entry.connected = false
		end,
	}
end

function Handle:_stop(state: string)
	if self.state ~= "playing" then
		return
	end
	self._stopping = true -- the Cancelled events our own Cancel() causes are not "interruptions"
	for _, t in self.tweens do
		if t.started then
			t.tween:Cancel()
		else
			-- a chained step not played yet: it never will be (its tween is
			-- left unplayed, not Cancel()ed)
			if t._unschedule then
				pcall(t._unschedule)
				t._unschedule = nil
			end
		end
	end
	self:_finish(state)
end

-- Stops every step's tween and every chained step not started yet. Safe to
-- call more than once.
function Handle:cancel()
	self:_stop("cancelled")
end

local function stateName(state: any): string
	local s = tostring(state)
	return (string.gsub(s, "^Enum%.PlaybackState%.", ""))
end

-- ---------------------------------------------------------------- motion

function Motion.new(tokens: { [string]: any }, adapter: { [string]: any }?, env: { [string]: any }?)
	assert(type(tokens) == "table", "Motion.new: tokens must be the table returned by MotionTokens")
	if tokens.schema ~= Motion.TOKENS_SCHEMA then
		error(string.format("Motion.new: tokens schema is %s, expected %s (compile with tig-motion)", tostring(tokens.schema), Motion.TOKENS_SCHEMA), 2)
	end
	assert(type(tokens.motions) == "table", "Motion.new: tokens.motions missing")
	if adapter ~= nil then
		assert(type(adapter) == "table" and type(adapter.create) == "function", "Motion.new: adapter needs create(instance, tweenInfo, goals)")
	end
	local self = setmetatable({}, Motion)
	self.tokens = tokens
	self._adapter = adapter
	self._dt = (env and env.datatypes) or defaultDatatypes()
	-- live handles per instance (weak keys: a destroyed instance is not kept alive)
	self._live = setmetatable({}, { __mode = "k" })
	return self
end

function Motion:adapter()
	if self._adapter == nil then
		self._adapter = Motion.tweenServiceAdapter()
	end
	return self._adapter
end

function Motion:has(name: string): boolean
	return self.tokens.motions[name] ~= nil
end

-- GuiObject children in stagger order: LayoutOrder, then Name, then the
-- order GetChildren() returned (so equal keys stay deterministic).
function Motion.orderedChildren(parent: any): { any }
	local list = {}
	for i, child in parent:GetChildren() do
		local ok, isGui = pcall(function()
			return child:IsA("GuiObject")
		end)
		if ok and isGui then
			local lo = 0
			pcall(function()
				lo = child.LayoutOrder or 0
			end)
			table.insert(list, { child = child, index = i, order = lo, name = tostring(child.Name) })
		end
	end
	table.sort(list, function(a, b)
		if a.order ~= b.order then
			return a.order < b.order
		end
		if a.name ~= b.name then
			return a.name < b.name
		end
		return a.index < b.index
	end)
	local out = table.create(#list)
	for i, e in list do
		out[i] = e.child
	end
	return out
end

local function describe(inst): string
	local ok, n = pcall(function()
		return inst.Name
	end)
	return if ok then tostring(n) else tostring(inst)
end

-- The live handle (if any) of this Motion that animates inst.prop.
local function liveOwner(live, inst, prop)
	local set = live[inst]
	if not set then
		return nil
	end
	for h in set do
		if h.state == "playing" and h._props[inst] and h._props[inst][prop] then
			return h
		end
	end
	return nil
end

-- Plans one target instance WITHOUT side effects: reads only. Problems are
-- appended to `problems`; nothing is written.
local function planSteps(self, instance, steps, extraDelay: number, childRank: number?, plan, problems)
	local dt = self._dt
	local ordered = table.clone(steps)
	table.sort(ordered, function(a, b)
		if a.step.delay ~= b.step.delay then
			return a.step.delay < b.step.delay
		end
		return a.index < b.index
	end)
	local last = {}
	for _, entry in ordered do
		local s = entry.step
		if not KINDS[s.kind] then
			table.insert(problems, string.format("step %d: unknown value kind '%s' in tokens", entry.index, tostring(s.kind)))
			continue
		end
		local base = last[s.property]
		local rest, writeFrom = nil, nil
		if base == nil then
			-- the property must exist and hold the right kind of value
			local okRead, current = pcall(function()
				return instance[s.property]
			end)
			local okComp, comps = false, nil
			if okRead then
				okComp, comps = pcall(components, s.kind, current)
			end
			if not okRead or not okComp then
				table.insert(problems, string.format("%s has no %s property of type %s", describe(instance), s.property, s.kind))
				continue
			end
			-- rest value: the one a live handle captured before it moved the
			-- property, so a replay mid-motion does not drift
			local owner = liveOwner(self._live, instance, s.property)
			rest = (owner and owner._rest[instance] and owner._rest[instance][s.property]) or comps
			if s.from ~= nil then
				base = s.from
				writeFrom = s.from
			else
				base = rest
			end
		end
		local target = if s.by then add(base, s.to) else s.to
		local okGoal, goal = pcall(toValue, dt, s.kind, target)
		local okFrom, fromValue = true, nil
		if writeFrom then
			okFrom, fromValue = pcall(toValue, dt, s.kind, writeFrom)
		end
		if not okGoal or not okFrom then
			table.insert(problems, string.format("cannot build a %s value for %s.%s: %s", s.kind, describe(instance), s.property, tostring(if okGoal then fromValue else goal)))
			continue
		end
		last[s.property] = target
		table.insert(plan, {
			instance = instance,
			property = s.property,
			step = entry.index,
			child = childRank,
			goal = goal,
			rest = rest,
			fromValue = fromValue,
			fields = {
				Time = s.duration,
				EasingStyle = s.style,
				EasingDirection = s.direction,
				RepeatCount = 0,
				Reverses = false,
				DelayTime = s.delay + extraDelay,
			},
		})
	end
end

--[[
Plays motion `name` on `guiObject`. opts.trace: a TweenTrace recorder to mark.

Everything is checked first (every target, every property, every value); on
any problem play() raises and nothing has changed: no mark, no `from` write,
no tween, no handle cancelled. Then, in order: the trace mark, the live
handles of this Motion that animate any of the same instance properties are
superseded (their tweens cancelled, state "interrupted"), `from` values are
written, the tweens are created and played.
]]
function Motion:play(name: string, guiObject: any, opts: { [string]: any }?)
	local m = self.tokens.motions[name]
	if m == nil then
		error(string.format("Motion:play: unknown motion '%s'", tostring(name)), 2)
	end
	if guiObject == nil then
		error("Motion:play: guiObject is nil", 2)
	end
	local o = opts or {}
	local selfSteps, childSteps = {}, {}
	for i, s in m.steps do
		local entry = { step = s, index = i }
		if s.target == "children" then
			table.insert(childSteps, entry)
		else
			table.insert(selfSteps, entry)
		end
	end

	-- 1. plan and validate: reads only
	local plan, problems = {}, {}
	if #selfSteps > 0 then
		planSteps(self, guiObject, selfSteps, 0, nil, plan, problems)
	end
	if #childSteps > 0 then
		local okKids, kids = pcall(Motion.orderedChildren, guiObject)
		if not okKids then
			table.insert(problems, "cannot list the children of " .. describe(guiObject) .. ": " .. tostring(kids))
		else
			local stagger = (m.stagger and m.stagger.children) or 0
			for k, child in kids do
				planSteps(self, child, childSteps, stagger * (k - 1), k - 1, plan, problems)
			end
		end
	end
	if #problems > 0 then
		error(string.format("Motion:play('%s'): nothing was changed: %s", name, table.concat(problems, "; ")), 2)
	end
	local adapter = self:adapter()

	-- 2. side effects
	if o.trace ~= nil then
		o.trace:mark(Motion.MARK_PREFIX .. name)
	end
	local superseded = {}
	for _, p in plan do
		local owner = liveOwner(self._live, p.instance, p.property)
		if owner and not superseded[owner] then
			superseded[owner] = true
		end
	end
	for owner in superseded do
		owner:_stop("interrupted")
	end
	table.sort(plan, function(a, b)
		if a.step ~= b.step then
			return a.step < b.step
		end
		return (a.child or -1) < (b.child or -1)
	end)
	-- chained steps: a later step on the same instance property starts when
	-- its time has come AND the earlier one has ended (see the header)
	local schedule = adapter.schedule
	if schedule ~= nil then
		local byKey = {}
		for _, p in plan do
			local perInst = byKey[p.instance]
			if not perInst then
				perInst = {}
				byKey[p.instance] = perInst
			end
			local list = perInst[p.property]
			if not list then
				list = {}
				perInst[p.property] = list
			end
			table.insert(list, p)
		end
		for _, perInst in byKey do
			for _, list in perInst do
				table.sort(list, function(a, b)
					if a.fields.DelayTime ~= b.fields.DelayTime then
						return a.fields.DelayTime < b.fields.DelayTime
					end
					return a.step < b.step
				end)
				for i = 2, #list do
					local p = list[i]
					p.chained = true
					p.after = list[i - 1]
					p.startAt = p.fields.DelayTime
					p.fields = table.clone(p.fields)
					p.fields.DelayTime = 0 -- the scheduler waits the delay
				end
			end
		end
	end
	local handle = newHandle(name, self._live)
	for _, p in plan do
		if p.fromValue ~= nil then
			p.instance[p.property] = p.fromValue
		end
		handle._props[p.instance] = handle._props[p.instance] or {}
		handle._props[p.instance][p.property] = true
		if p.rest then
			handle._rest[p.instance] = handle._rest[p.instance] or {}
			handle._rest[p.instance][p.property] = p.rest
		end
	end
	for _, p in plan do
		local info = if adapter.tweenInfo then adapter.tweenInfo(p.fields) else p.fields
		p.tween = adapter.create(p.instance, info, { [p.property] = p.goal })
		p.tweenInfo = info
		table.insert(handle.tweens, p)
	end
	for inst in handle._props do
		local set = self._live[inst]
		if not set then
			set = {}
			self._live[inst] = set
		end
		set[handle] = true
	end
	handle._pending = #handle.tweens
	local next_ = {} -- [step entry] = the chained entry that waits for it
	for _, p in handle.tweens do
		if p.after then
			next_[p.after] = p
		end
	end
	local function tryStart(p)
		if p.started or handle.state ~= "playing" or handle._stopping then
			return
		end
		if p._due and p.after._ended then
			p.started = true
			p.tween:Play()
		end
	end
	for _, p in handle.tweens do
		local done = false
		local conn = p.tween.Completed:Connect(function(state)
			if done or handle.state ~= "playing" or handle._stopping then
				return
			end
			local st = stateName(state)
			if st ~= "Completed" and st ~= "Cancelled" then
				return
			end
			done = true
			p._ended = true
			if st == "Cancelled" then
				handle._interrupted = true
			end
			handle._pending -= 1
			if handle._pending == 0 then
				handle:_finish(if handle._interrupted then "interrupted" else "completed")
			elseif next_[p] then
				tryStart(next_[p])
			end
		end)
		table.insert(handle._connections, conn)
	end
	if #handle.tweens == 0 then
		handle:_finish("completed")
	else
		for _, p in handle.tweens do
			if p.chained then
				p.started = false
				local cancelTimer = schedule(p.startAt, function()
					p._unschedule = nil
					p._due = true
					tryStart(p)
				end)
				if not p._due and type(cancelTimer) == "function" then
					p._unschedule = cancelTimer
				end
			else
				p.started = true
				p.tween:Play()
			end
		end
	end
	return handle
end

return Motion
