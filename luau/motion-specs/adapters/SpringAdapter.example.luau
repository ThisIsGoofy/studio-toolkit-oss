--!nonstrict
--[[
EXAMPLE ADAPTER (interface stub, no third-party code).

Shows how a generic spring library could consume the same motion tokens as
TweenService. Nothing here names or bundles a real library: the caller passes
`springLib`, any object with these three functions:

	springLib.target(instance, dampingRatio, frequency, goals)  -- start springs toward goals
	springLib.stop(instance, propertyNames)                      -- stop them where they are
	springLib.onSettled(instance, propertyNames, callback) -> disconnect function

Mapping (a design choice, documented, not a Roblox rule): a spring has no
duration or easing, so `Time` becomes the frequency (about one settle per
duration) and the easing style chooses a damping ratio (Back and Elastic
overshoot, so they get less damping). `DelayTime` is honoured with the
`schedule(seconds, fn)` function passed in (task.delay in Roblox).

	local SpringAdapter = require(path.to.SpringAdapter.example)
	local motion = Motion.new(tokens, SpringAdapter.new(mySpringLib, task.delay))
]]

local SpringAdapter = {}

local DAMPING = { Back = 0.6, Elastic = 0.35, Bounce = 0.45 }

function SpringAdapter.new(springLib, schedule: (number, () -> ()) -> any)
	assert(type(springLib) == "table", "SpringAdapter.new: springLib required")
	assert(type(schedule) == "function", "SpringAdapter.new: schedule(seconds, fn) required")
	return {
		name = "spring (example)",
		-- keep the plain fields: the spring needs Time, EasingStyle and DelayTime
		tweenInfo = nil,
		create = function(instance, info, goals)
			local props = {}
			for k in goals do
				table.insert(props, k)
			end
			local listeners = {}
			local cancelled, disconnect = false, nil
			local tweenLike = {}
			tweenLike.Completed = {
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
			local function fire(state)
				for _, fn in table.clone(listeners) do
					fn(state)
				end
			end
			function tweenLike:Play()
				schedule(info.DelayTime or 0, function()
					if cancelled then
						return
					end
					local damping = DAMPING[info.EasingStyle] or 1.0
					local frequency = 1 / math.max(info.Time, 1e-3)
					springLib.target(instance, damping, frequency, goals)
					disconnect = springLib.onSettled(instance, props, function()
						fire("Completed")
					end)
				end)
			end
			function tweenLike:Cancel()
				cancelled = true
				springLib.stop(instance, props)
				if disconnect then
					disconnect()
				end
				fire("Cancelled")
			end
			return tweenLike
		end,
	}
end

return SpringAdapter
