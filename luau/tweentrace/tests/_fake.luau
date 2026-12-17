--!nonstrict
-- Fake clock, fake instances and a fake adapter for offline tests of the
-- TweenTrace core. No Roblox engine involved.
local Fake = {}

-- A manual clock. `autoStep` (seconds) is added on every read, so callback
-- durations are non-zero when a test wants them to be.
function Fake.clock(start: number?, autoStep: number?)
	local c = { now = start or 100.0, autoStep = autoStep or 0, reads = 0 }
	function c.read(): number
		c.reads += 1
		local v = c.now
		c.now += c.autoStep
		return v
	end
	function c.advance(dt: number)
		c.now += dt
	end
	return c
end

function Fake.instance(name: string, props: { [string]: any }, parent: any?)
	return { name = name, props = props, Parent = parent, destroyed = false, failRead = false, class = props.__class or "GuiObject" }
end

function Fake.destroy(inst)
	inst.destroyed = true
	inst.Parent = nil
end

function Fake.adapter()
	local a = { eventName = "fake-render-step", cb = nil, binds = 0, unbinds = 0 }
	a.read = function(inst, prop)
		if inst.failRead then
			error("fake read failure")
		end
		local v = inst.props[prop]
		if v == nil then
			error("unknown property " .. tostring(prop))
		end
		return v
	end
	a.effectiveVisible = function(inst)
		local node = inst
		while node ~= nil do
			if node.class == "ScreenGui" then
				return node.props.Enabled == true
			end
			if node.props.Visible == false then
				return false
			end
			node = node.Parent
		end
		return false
	end
	a.parentOf = function(inst)
		return inst.Parent
	end
	a.isGone = function(inst, originalParent)
		if inst.destroyed then
			return "destroyed"
		elseif inst.Parent ~= originalParent then
			return "reparented"
		end
		return nil
	end
	a.bind = function(fn)
		a.cb = fn
		a.binds += 1
		return function()
			a.cb = nil
			a.unbinds += 1
		end
	end
	a.describe = function(inst)
		return inst.name
	end
	-- drive one rendered frame
	a.step = function(dt: number)
		if a.cb then
			a.cb(dt)
		end
	end
	return a
end

-- Counts rows of one kind.
function Fake.count(rows, kind: string): number
	local n = 0
	for _, r in rows do
		if r[1] == kind then
			n += 1
		end
	end
	return n
end

function Fake.ofKind(rows, kind: string)
	local out = {}
	for _, r in rows do
		if r[1] == kind then
			table.insert(out, r)
		end
	end
	return out
end

return Fake
