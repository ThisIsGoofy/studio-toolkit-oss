--!nonstrict
-- Fakes for the Lune tests: GUI-like instances and a TweenService-like adapter
-- that records every TweenInfo and goal it is given.
local roblox = require("@lune/roblox")

local Fake = {}

Fake.datatypes = { UDim2 = roblox.UDim2, UDim = roblox.UDim, Color3 = roblox.Color3, Vector2 = roblox.Vector2 }

-- A GuiObject-like table. `className` defaults to "Frame"; IsA("GuiObject")
-- is true unless `gui = false` (for example a UIListLayout child).
function Fake.instance(name: string, props: { [string]: any }?, opts: { [string]: any }?)
	local o = opts or {}
	local inst = {
		Name = name,
		LayoutOrder = 0,
		_children = {},
		_gui = if o.gui == nil then true else o.gui,
		_className = o.className or "Frame",
	}
	for k, v in props or {} do
		inst[k] = v
	end
	function inst:GetChildren()
		return table.clone(self._children)
	end
	function inst:IsA(class: string): boolean
		if class == "GuiObject" then
			return self._gui
		end
		return class == self._className
	end
	return inst
end

function Fake.child(parent, child)
	table.insert(parent._children, child)
	return child
end

-- Adapter whose tweens never run on their own: tests call t:complete().
function Fake.adapter()
	local log = { created = {}, played = 0, cancelled = 0 }
	local adapter = { log = log }
	adapter.tweenInfo = function(f)
		-- a stand-in for TweenInfo.new(time, style, direction, repeatCount, reverses, delayTime)
		return {
			Time = f.Time,
			EasingStyle = f.EasingStyle,
			EasingDirection = f.EasingDirection,
			RepeatCount = f.RepeatCount,
			Reverses = f.Reverses,
			DelayTime = f.DelayTime,
			_fake = "TweenInfo",
		}
	end
	adapter.create = function(instance, info, goals)
		local listeners = {}
		local tween = { instance = instance, info = info, goals = goals, playing = false, cancelled = false }
		tween.Completed = {
			Connect = function(_, fn)
				table.insert(listeners, fn)
				return {
					Disconnect = function()
						local i = table.find(listeners, fn)
						if i then
							table.remove(listeners, i)
						end
					end,
				}
			end,
		}
		function tween:Play()
			self.playing = true
			log.played += 1
		end
		function tween:Cancel()
			self.playing = false
			self.cancelled = true
			log.cancelled += 1
			for _, fn in table.clone(listeners) do
				fn("Cancelled")
			end
		end
		function tween:complete()
			self.playing = false
			for _, fn in table.clone(listeners) do
				fn("Completed")
			end
		end
		table.insert(log.created, tween)
		return tween
	end
	return adapter
end

-- A recorder stand-in that only records marks.
function Fake.recorder()
	local rec = { marks = {} }
	function rec:mark(label: string): boolean
		table.insert(self.marks, label)
		return true
	end
	return rec
end

return Fake
