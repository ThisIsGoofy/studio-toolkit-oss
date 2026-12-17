--!nonstrict
--[[
CameraLease runtime kit: LocalScript (StarterPlayerScripts.CameraLeaseKitRunner).

On Play it waits for the character, then runs every end path of CameraLease
(kit/RunnerCore.luau) and prints one line per case to the Output:
  CLEASE|<case>|PASS|<details>  /  CLEASE|<case>|FAIL|<details>
The parser (parser/clease_parse.py) turns the saved Output or Studio log into
a JSON matrix. Kit 0.3.0: each session draws a random nonce (HttpService GUID,
32 hex digits) and puts nonce=<hex> first in every CLEASE line's details, and
runner=<this script's name> in the _start line (see the parser's "Session
nonce" section for what that does and does not prove).

Attributes on this script: AutoRun (bool, default true), Cases (string,
"all" or a comma list), StartDelay (seconds to let the default camera settle).
]]
local Players = game:GetService("Players")
local ReplicatedStorage = game:GetService("ReplicatedStorage")
local RunService = game:GetService("RunService")
local HttpService = game:GetService("HttpService")

local kit = ReplicatedStorage:WaitForChild("CameraLeaseKit")
local CameraLease = require(kit:WaitForChild("CameraLease"))
local RunnerCore = require(kit:WaitForChild("RunnerCore"))
local respawnRemote = kit:WaitForChild("CameraLeaseKitRespawn")

local player = Players.LocalPlayer
local runner = script

if runner:GetAttribute("AutoRun") == false then
	print("CameraLeaseKit: AutoRun is off; nothing to do")
	return
end

local function currentHumanoid()
	local character = player.Character
	return character and character:FindFirstChildOfClass("Humanoid") or nil
end

local waitCounter = 0
local env = {}
env.scriptable = Enum.CameraType.Scriptable

function env.readCamera()
	local cam = workspace.CurrentCamera
	if cam == nil then
		return { type = nil, subject = nil, fov = nil, cframe = nil }
	end
	return { type = cam.CameraType, subject = cam.CameraSubject, fov = cam.FieldOfView, cframe = cam.CFrame }
end

-- Tolerant: CFrame components may come back with float32 precision.
function env.cframeEq(a, b)
	if typeof(a) ~= "CFrame" or typeof(b) ~= "CFrame" then
		return false
	end
	if (a.Position - b.Position).Magnitude > 1e-3 then
		return false
	end
	return a.LookVector:Dot(b.LookVector) > 0.9999 and a.UpVector:Dot(b.UpVector) > 0.9999
end

function env.humanoid()
	return currentHumanoid()
end

function env.isAlive(inst)
	return typeof(inst) == "Instance" and inst:IsDescendantOf(game)
end

function env.makeCFrame(i)
	return CFrame.new(10 + i, 12, 20) * CFrame.Angles(0, math.rad(15 * i), 0)
end

local focusFolder = Instance.new("Folder")
focusFolder.Name = "CameraLeaseKitFocus"
focusFolder.Parent = workspace

function env.makeFocus(name)
	local part = focusFolder:FindFirstChild(name)
	if part == nil then
		part = Instance.new("Part")
		part.Name = name
		part.Anchored = true
		part.CanCollide = false
		part.Size = Vector3.new(2, 2, 2)
		part.Position = Vector3.new(0, 8, -20)
		part.Parent = focusFolder
	end
	return part
end

-- Resumes on the n-th render step, at RenderPriority.Last, so the reads see
-- the values about to be drawn (after the camera scripts and the re-assert).
function env.waitFrames(n)
	local thread = coroutine.running()
	waitCounter += 1
	local name = "CameraLeaseKit.Wait." .. tostring(waitCounter)
	local count = 0
	RunService:BindToRenderStep(name, Enum.RenderPriority.Last.Value, function()
		count += 1
		if count >= n then
			RunService:UnbindFromRenderStep(name)
			task.spawn(thread)
		end
	end)
	coroutine.yield()
end

function env.waitSeconds(s)
	task.wait(s)
end

function env.now()
	return os.clock()
end

function env.newGui(name)
	local gui = Instance.new("ScreenGui")
	gui.Name = name
	gui.ResetOnSpawn = false
	local label = Instance.new("TextLabel")
	label.Size = UDim2.fromScale(0.4, 0.1)
	label.Position = UDim2.fromScale(0.3, 0.8)
	label.Text = "Camera test dialog"
	label.Parent = gui
	gui.Parent = player:WaitForChild("PlayerGui")
	return gui
end

function env.closeGui(gui, how)
	if how == "disable" then
		gui.Enabled = false
	else
		gui:Destroy()
	end
end

-- Asks the kit's server script to call LoadCharacter, then waits for a new
-- character with a Humanoid (up to 10 s). Kit 0.3.0 modes:
--   "double": the server calls LoadCharacter twice back to back; waits for the
--             second new character and its Humanoid;
--   "slow":   the server swaps in a copy of the character WITHOUT its Humanoid
--             and parents the Humanoid back `seconds` later; returns at the
--             CharacterAdded, with gap = the Humanoid was missing right then.
function env.requestRespawn(mode, seconds)
	local before = player.Character
	if mode == nil then
		respawnRemote:FireServer()
		local deadline = os.clock() + 10
		while os.clock() < deadline do
			local character = player.Character
			if character ~= nil and character ~= before and character:FindFirstChildOfClass("Humanoid") then
				return true, { gap = false }
			end
			task.wait(0.05)
		end
		return false, {}
	end
	local added, gapAtAdd = 0, nil
	local need = if mode == "double" then 2 else 1
	local conn = player.CharacterAdded:Connect(function(character)
		added += 1
		if added == need then
			gapAtAdd = character:FindFirstChildOfClass("Humanoid") == nil
		end
	end)
	respawnRemote:FireServer(mode, seconds)
	local deadline = os.clock() + 10
	local ok = false
	while os.clock() < deadline do
		local character = player.Character
		if added >= need and character ~= nil and character ~= before then
			if mode == "slow" or character:FindFirstChildOfClass("Humanoid") then
				ok = true
				break
			end
		end
		task.wait()
	end
	conn:Disconnect()
	return ok, { gap = gapAtAdd == true }
end

-- Asks the server to set Player.Character = nil (and remove the old one),
-- then waits until the client sees no character (up to 5 s).
function env.clearCharacter()
	respawnRemote:FireServer("clear")
	local deadline = os.clock() + 5
	while os.clock() < deadline do
		if player.Character == nil then
			return true
		end
		task.wait()
	end
	return false
end

-- A plain camera script (no lease): writes the given properties on every
-- render step, after the camera scripts and CameraLease's re-assert
-- (RenderPriority.Camera + 2). Returns stop().
function env.startWriter(values)
	waitCounter += 1
	local name = "CameraLeaseKit.Writer." .. tostring(waitCounter)
	RunService:BindToRenderStep(name, Enum.RenderPriority.Camera.Value + 2, function()
		local cam = workspace.CurrentCamera
		if cam == nil then
			return
		end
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
	return function()
		RunService:UnbindFromRenderStep(name)
	end
end

-- The kit's own cleanup after the competing-writer case.
function env.resetCamera(st)
	local cam = workspace.CurrentCamera
	if cam == nil then
		return
	end
	cam.CameraType = st.type
	cam.FieldOfView = st.fov
	if st.subject ~= nil then
		cam.CameraSubject = st.subject
	end
end

function env.replaceCamera()
	local newCam = Instance.new("Camera")
	newCam.Name = "CameraLeaseKitCamera"
	newCam.Parent = workspace
	workspace.CurrentCamera = newCam
end

-- Instances inside the local character are printed as LocalCharacter.<path>,
-- so saved logs (evidence) never carry the player's username.
function env.describe(v)
	if typeof(v) == "Instance" then
		local character = player.Character
		if character ~= nil and (v == character or v:IsDescendantOf(character)) then
			local path = {}
			local node = v
			while node ~= nil and node ~= character do
				table.insert(path, 1, node.Name)
				node = node.Parent
			end
			table.insert(path, 1, "LocalCharacter")
			return table.concat(path, ".")
		elseif v:IsDescendantOf(game) then
			return v:GetFullName()
		end
		return "(removed)." .. v.Name
	end
	return tostring(v)
end

function env.emit(line)
	print(line)
end

-- wait for a character and a settled default camera
local character = player.Character or player.CharacterAdded:Wait()
character:WaitForChild("Humanoid", 10)
task.wait(runner:GetAttribute("StartDelay") or 3)

local cases = nil
local casesAttr = runner:GetAttribute("Cases")
if type(casesAttr) == "string" and casesAttr ~= "" and casesAttr ~= "all" then
	cases = {}
	for name in string.gmatch(casesAttr, "[^,%s]+") do
		table.insert(cases, name)
	end
end

local session = string.sub(HttpService:GenerateGUID(false), 1, 8)
-- a second GUID for the nonce (32 hex digits, dashes removed)
local nonce = string.lower((string.gsub(HttpService:GenerateGUID(false), "-", "")))
print(string.format("CameraLeaseKit: session %s starting (%s)", session, if RunService:IsStudio() then "studio" else "client"))
local passed, failed = RunnerCore.run(CameraLease, env, { session = session, cases = cases, nonce = nonce, runner = runner.Name })
print(string.format("CameraLeaseKit: session %s finished: %d passed, %d failed", session, passed, failed))
