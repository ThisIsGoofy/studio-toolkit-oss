--!nonstrict
--[[
motion-specs Studio check kit: LocalScript (StarterPlayerScripts.MotionSpecsKitRunner).

On Play it runs every case of kit/RunnerCore.luau against the real
TweenService, on Frames in its own ScreenGui in PlayerGui, and prints:
  MotionSpecsKit: session <id> starting
  MSKIT|_start|INFO|session=<id> kit=<ver> motion=<ver> engine=<ver> cases=<...>
  MSKIT|<case>|INFO|...            (some cases, before their verdict)
  MSKIT|<case>|PASS|...  or  MSKIT|<case>|FAIL|... problems=...
  MSKIT|_done|INFO|session=<id> passed=<n> failed=<m>
  MotionSpecsKit: session <id> finished: <n> passed, <m> failed
kit/parse_kit.py turns the Studio log (or a saved Output) into a JSON result.

Client-only: no server script, no remotes, no DataStore, HTTP requests,
Marketplace, Teleport, sounds or loadstring. HttpService:GenerateGUID is a
local id generator (no request).

Attributes on this script: AutoRun (bool, default true), Cases (string,
"all" or a comma list), StartDelay (seconds to let Play settle, default 2).
]]
local Players = game:GetService("Players")
local ReplicatedStorage = game:GetService("ReplicatedStorage")
local RunService = game:GetService("RunService")
local TweenService = game:GetService("TweenService")
local HttpService = game:GetService("HttpService")

local kit = ReplicatedStorage:WaitForChild("MotionSpecsKit")
local Motion = require(kit:WaitForChild("Motion"))
local tokens = require(kit:WaitForChild("MotionTokens"))
local RunnerCore = require(kit:WaitForChild("RunnerCore"))

local player = Players.LocalPlayer
local runner = script

if runner:GetAttribute("AutoRun") == false then
	print("MotionSpecsKit: AutoRun is off; nothing to do")
	return
end

local playerGui = player:WaitForChild("PlayerGui")

local env = {}
env.adapter = nil -- Motion's default adapter: TweenService
env.motionEnv = nil -- Roblox datatypes

function env.udim2(xs, xo, ys, yo)
	return UDim2.new(xs, xo, ys, yo)
end

function env.color3(r, g, b)
	return Color3.new(r, g, b)
end

local guiCount = 0
function env.newFrame(name, props)
	guiCount += 1
	local gui = Instance.new("ScreenGui")
	gui.Name = "MotionSpecsKitCase" .. guiCount
	gui.ResetOnSpawn = false
	gui.IgnoreGuiInset = true
	local frame = Instance.new("Frame")
	frame.Name = name
	frame.AnchorPoint = Vector2.new(0.5, 0.5)
	frame.Position = UDim2.fromScale(0.5, 0.5)
	frame.BorderSizePixel = 0
	frame.BackgroundColor3 = Color3.fromRGB(90, 150, 220)
	for k, v in props or {} do
		frame[k] = v
	end
	frame.Parent = gui
	gui.Parent = playerGui
	return frame
end

function env.dispose(frame)
	local gui = frame.Parent
	if gui ~= nil and gui:IsA("ScreenGui") then
		gui:Destroy()
	else
		frame:Destroy()
	end
end

function env.plainTween(instance, f, goals)
	local info = TweenInfo.new(
		f.Time,
		Enum.EasingStyle[f.EasingStyle],
		Enum.EasingDirection[f.EasingDirection],
		f.RepeatCount,
		f.Reverses,
		f.DelayTime
	)
	return TweenService:Create(instance, info, goals)
end

function env.now()
	return os.clock()
end

function env.waitSeconds(s)
	task.wait(s)
end

function env.waitFrames(n)
	for _ = 1, n do
		RunService.RenderStepped:Wait()
	end
end

function env.onFrame(fn)
	local conn = RunService.RenderStepped:Connect(fn)
	return function()
		conn:Disconnect()
	end
end

function env.engineVersion()
	return version()
end

function env.emit(line)
	print(line)
end

task.wait(runner:GetAttribute("StartDelay") or 2)

local cases = nil
local casesAttr = runner:GetAttribute("Cases")
if type(casesAttr) == "string" and casesAttr ~= "" and casesAttr ~= "all" then
	cases = {}
	for name in string.gmatch(casesAttr, "[^,%s]+") do
		table.insert(cases, name)
	end
end

local session = string.lower(string.sub(HttpService:GenerateGUID(false), 1, 8))
print(string.format("MotionSpecsKit: session %s starting (%s)", session, if RunService:IsStudio() then "studio" else "client"))
local passed, failed = RunnerCore.run(Motion, tokens, env, { session = session, cases = cases })
print(string.format("MotionSpecsKit: session %s finished: %d passed, %d failed", session, passed, failed))
