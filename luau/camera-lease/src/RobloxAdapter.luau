--!nonstrict
--[[
RobloxAdapter: the only place CameraLease touches the engine (client side).

Adapter interface (every member is a function; CameraLease checks they exist):
	getCamera() -> Camera?                     workspace.CurrentCamera
	connectCameraChanged(fn) -> conn           fn() when workspace.CurrentCamera is replaced
	connectRespawn(fn) -> conn                 fn() on LocalPlayer.CharacterAdded
	connectGuiClosed(gui, fn) -> conn          fn(why) when gui is disabled/hidden or removed
	isGuiOpen(gui) -> boolean                  in the DataModel and Enabled (LayerCollector) / Visible (GuiObject)
	isAlive(inst) -> boolean                   still a descendant of the DataModel
	getHumanoid() -> Humanoid?                 LocalPlayer.Character's Humanoid
	isScriptable(cameraType) -> boolean        == Enum.CameraType.Scriptable
	onNextRender(fn) -> cancel()               fn() once, on the next render step, after the camera scripts
	delay(seconds, fn) -> cancel()             task.delay / task.cancel
	now() -> number                            os.clock()
	warn(msg)                                  warn()
A "conn" is anything with a Disconnect method.

Docs used (create.roblox.com/docs): Camera, CameraType, Workspace.CurrentCamera,
Player.CharacterAdded, RunService:BindToRenderStep / UnbindFromRenderStep,
Enum.RenderPriority, LayerCollector.Enabled, Instance.AncestryChanged,
Instance.Destroying, task.delay, task.cancel.
]]

local RobloxAdapter = {}

-- Bindings run after the default camera scripts (RenderPriority.Camera), so a
-- re-assert wins over a camera-script write made in the same frame.
local REASSERT_PRIORITY_OFFSET = 1

local function multiConn(conns)
	return {
		Disconnect = function()
			for _, c in conns do
				c:Disconnect()
			end
			table.clear(conns)
		end,
	}
end

function RobloxAdapter.new(options)
	options = options or {}
	local Players = game:GetService("Players")
	local RunService = game:GetService("RunService")
	local player = options.player or Players.LocalPlayer
	local bindPrefix = options.bindPrefix or "CameraLease.Reassert."
	local counter = 0

	local adapter = {}

	function adapter.getCamera()
		return workspace.CurrentCamera
	end

	function adapter.connectCameraChanged(fn)
		local last = workspace.CurrentCamera
		return workspace:GetPropertyChangedSignal("CurrentCamera"):Connect(function()
			local cam = workspace.CurrentCamera
			if cam ~= last then
				last = cam
				fn(cam)
			end
		end)
	end

	function adapter.connectRespawn(fn)
		assert(player, "RobloxAdapter: no LocalPlayer (client only)")
		return player.CharacterAdded:Connect(function(character)
			fn(character)
		end)
	end

	function adapter.connectGuiClosed(gui, fn)
		local conns = {}
		if gui:IsA("LayerCollector") then
			table.insert(conns, gui:GetPropertyChangedSignal("Enabled"):Connect(function()
				if not gui.Enabled then
					fn("disabled")
				end
			end))
		elseif gui:IsA("GuiObject") then
			table.insert(conns, gui:GetPropertyChangedSignal("Visible"):Connect(function()
				if not gui.Visible then
					fn("hidden")
				end
			end))
		end
		table.insert(conns, gui.AncestryChanged:Connect(function()
			if not gui:IsDescendantOf(game) then
				fn("removed")
			end
		end))
		table.insert(conns, gui.Destroying:Connect(function()
			fn("removed")
		end))
		return multiConn(conns)
	end

	function adapter.isGuiOpen(gui)
		if typeof(gui) ~= "Instance" or not gui:IsDescendantOf(game) then
			return false
		end
		if gui:IsA("LayerCollector") then
			return gui.Enabled
		elseif gui:IsA("GuiObject") then
			return gui.Visible
		end
		return true
	end

	function adapter.isAlive(inst)
		return typeof(inst) == "Instance" and inst:IsDescendantOf(game)
	end

	function adapter.getHumanoid()
		local character = player and player.Character
		return character and character:FindFirstChildOfClass("Humanoid") or nil
	end

	function adapter.isScriptable(cameraType)
		return cameraType == Enum.CameraType.Scriptable
	end

	function adapter.onNextRender(fn)
		counter += 1
		local name = bindPrefix .. tostring(counter)
		local done = false
		RunService:BindToRenderStep(name, Enum.RenderPriority.Camera.Value + REASSERT_PRIORITY_OFFSET, function()
			if done then
				return
			end
			done = true
			RunService:UnbindFromRenderStep(name)
			fn()
		end)
		return function()
			if not done then
				done = true
				RunService:UnbindFromRenderStep(name)
			end
		end
	end

	function adapter.delay(seconds, fn)
		local thread = task.delay(seconds, fn)
		return function()
			pcall(task.cancel, thread)
		end
	end

	function adapter.now()
		return os.clock()
	end

	function adapter.warn(msg)
		warn(msg)
	end

	return adapter
end

return RobloxAdapter
