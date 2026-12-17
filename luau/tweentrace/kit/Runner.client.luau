--!nonstrict
--[[
TweenTrace feasibility runner (LocalScript, Play mode only).

Fully automatic: on Play it runs the selected scenarios one after another
without any input, each in a fresh ScreenGui, records them with TweenTrace,
computes the engine's own expected values with TweenService:GetValue, and
prints each dump as TTRACE| chunk lines to Output (and so to the Studio log).
Progress and completion are printed as control lines (see RunnerCore):
TTRACE-START, one TTRACE-PROGRESS per scenario, and a final TTRACE-DONE.

Attributes on this script (build_place.luau --pass sets them; no need to
touch them in Studio):
  DeviceClass  "desktop-studio" | "emulator" | "physical"   (required label)
  Groups       "" (default: all groups on desktop, the representative set
               otherwise) | "all" | "representative" | comma list
  AutoRun      true/false (default true)
  ChunkPause   lines printed between short waits (default 100)
  SamplingMode "render_last" | "render_last+probes" (default; see RunnerCore
               SAMPLING_MODES). Recorded in every dump's meta.sampling.

Expected values are emitted on two time bases (both in every dump):
  expected_frames             play_clock: alpha from os.clock at Play() to the
                              sample's os.clock (the v0 table, unchanged);
  expected_frames_frame_step  frame_step: the engine's measured tween clock
                              (RunnerCore.frameStepTimes). The dump declares
                              expected_time_base = "frame_step".
]]

local Players = game:GetService("Players")
local RunService = game:GetService("RunService")
local TweenService = game:GetService("TweenService")
local UserInputService = game:GetService("UserInputService")
local ReplicatedStorage = game:GetService("ReplicatedStorage")

local Kit = ReplicatedStorage:WaitForChild("TweenTraceKit")
local TweenTrace = require(Kit:WaitForChild("TweenTrace"))
local Scenarios = require(Kit:WaitForChild("Scenarios"))
local RunnerCore = require(Kit:WaitForChild("RunnerCore"))

local VALID_CLASSES = { ["desktop-studio"] = true, emulator = true, physical = true }

local deviceClass = script:GetAttribute("DeviceClass") or "desktop-studio"
if not VALID_CLASSES[deviceClass] then
	error("TweenTrace runner: DeviceClass must be desktop-studio, emulator or physical, got " .. tostring(deviceClass))
end
local groups = script:GetAttribute("Groups")
if groups == nil or groups == "" then
	groups = RunnerCore.defaultGroups(deviceClass)
end
local autoRun = script:GetAttribute("AutoRun")
if autoRun == nil then
	autoRun = true
end
local chunkPause = script:GetAttribute("ChunkPause") or 100
local samplingMode = script:GetAttribute("SamplingMode")
if samplingMode == nil or samplingMode == "" then
	samplingMode = RunnerCore.DEFAULT_SAMPLING_MODE
end
if RunnerCore.SAMPLING_MODES[samplingMode] == nil then
	error("TweenTrace runner: SamplingMode must be render_last or render_last+probes, got " .. tostring(samplingMode))
end

local session = string.format("%x%04x", os.time(), math.random(0, 0xffff))

local UDIM2_PROPS = { Position = true, Size = true }

local function toValue(prop: string, v: any): any
	if UDIM2_PROPS[prop] then
		return UDim2.new(v[1], v[2], v[3], v[4])
	end
	return v
end

local function encode(v: any): any
	local _, enc = TweenTrace.encodeValue(v)
	return enc
end

local function busyWait(seconds: number)
	local t = os.clock()
	while os.clock() - t < seconds do
		-- deliberate CPU busy-wait (scenario load)
	end
end

local function waitFrames(n: number)
	for _ = 1, n do
		RunService.RenderStepped:Wait()
	end
end

local function buildScenario(sc, playerGui)
	local gui = Instance.new("ScreenGui")
	gui.Name = "TweenTraceScenario"
	gui.ResetOnSpawn = false
	gui.IgnoreGuiInset = true
	local objs = {}
	for _, o in sc.objects do
		local inst = Instance.new(o.class)
		inst.Name = o.name
		inst.BorderSizePixel = 0
		inst.BackgroundColor3 = Color3.fromRGB(90, 150, 220)
		for k, v in o.props do
			inst[k] = toValue(k, v)
		end
		if o.uiScale then
			local s = Instance.new("UIScale")
			s.Scale = o.uiScale
			s.Parent = inst
		end
		inst.Parent = if o.parent then objs[o.parent] else gui
		objs[o.name] = inst
	end
	gui.Parent = playerGui
	return gui, objs
end

local function engineGetValue(alpha: number, style: string, direction: string): number
	return TweenService:GetValue(alpha, Enum.EasingStyle[style], Enum.EasingDirection[direction])
end

local timerCount = 0
local function bindFrameTimer(fn)
	timerCount += 1
	local name = "TweenTraceFrameTimer" .. timerCount
	RunService:BindToRenderStep(name, Enum.RenderPriority.Last.Value, fn)
	return function()
		RunService:UnbindFromRenderStep(name)
	end
end

local function emit(dump, runId)
	local lines = TweenTrace.encode(dump, { run = runId })
	for i, line in lines do
		print(line)
		if i % chunkPause == 0 then
			task.wait()
		end
	end
	return #lines
end

-- How the engine stores a fractional UDim offset (it is an integer): probed
-- once per session on a scratch Frame that is never parented, and written into
-- every dump's meta so the analyzer's integer-aware timing uses the engine's
-- own rule instead of a guess.
local offsetProbe = nil
local function probeOffsets()
	if offsetProbe == nil then
		local f = Instance.new("Frame")
		offsetProbe = RunnerCore.probeRounding(function(x)
			f.Position = UDim2.new(0, x, 0, 0)
		end, function()
			return f.Position.X.Offset
		end)
		f:Destroy()
	end
	return offsetProbe
end

-- How the engine stores a fractional offset that a TWEEN writes (the probe
-- above measures the UDim2 constructor, a different code path). v2 probe, see
-- RunnerCore.TWEEN_PROBE: the objects are built like a scenario's (enabled
-- ScreenGui, parented before TweenService:Create, a few frames to settle,
-- Play() from Heartbeat), the value is read on every rendered frame at
-- RenderStep Last, and the raw readings go into every dump's meta. Run once per
-- session, before the scenarios; a second attempt is made only when the first
-- one never saw the tween move.
local tweenProbe = nil
local function probeTweenOnce(playerGui, attempt: number)
	local P = RunnerCore.TWEEN_PROBE
	local gui = Instance.new("ScreenGui")
	gui.Name = "TweenTraceRoundingProbe"
	gui.ResetOnSpawn = false
	gui.IgnoreGuiInset = true
	local frames = {}
	for i in P.targets do
		local f = Instance.new("Frame")
		f.Name = "Probe" .. i
		f.BorderSizePixel = 0
		f.BackgroundColor3 = Color3.fromRGB(90, 150, 220)
		f.Size = UDim2.new(0, 4, 0, 4)
		f.Position = UDim2.new(0, 0, 0, 0)
		f.Parent = gui
		frames[i] = f
	end
	gui.Parent = playerGui
	waitFrames(3)
	local samples = {}
	local bindName = "TweenTraceRoundingProbe" .. attempt
	RunService:BindToRenderStep(bindName, Enum.RenderPriority.Last.Value, function()
		local s = { os.clock() }
		for i, f in frames do
			s[i + 1] = f.Position.X.Offset
		end
		table.insert(samples, s)
	end)
	local ok, playTOrErr = pcall(function()
		waitFrames(2)
		RunService.Heartbeat:Wait()
		local tweens = {}
		for i, target in P.targets do
			tweens[i] = TweenService:Create(frames[i], TweenInfo.new(P.duration, Enum.EasingStyle.Linear, Enum.EasingDirection.In), { Position = UDim2.new(0, target, 0, 0) })
		end
		local playT = os.clock()
		for _, tw in tweens do
			tw:Play()
		end
		while os.clock() - playT < P.duration + 0.1 do
			RunService.Heartbeat:Wait()
		end
		for _, tw in tweens do
			tw:Cancel()
		end
		return playT
	end)
	RunService:UnbindFromRenderStep(bindName)
	gui:Destroy()
	if not ok then
		error(playTOrErr, 0)
	end
	local playT = playTOrErr
	local readings, anchored = RunnerCore.tweenProbeReadings(samples, playT)
	local probe = { targets = P.targets, duration = P.duration, readings = readings }
	local c = RunnerCore.classifyTweenProbe(probe)
	return {
		version = P.version,
		method = "tween Linear 1 s from offset 0 to +3 and -3 in an enabled ScreenGui; offset read every frame at RenderStep Last; readings = {frame_step elapsed, v(+3), v(-3)}",
		attempt = attempt,
		anchored = anchored,
		targets = P.targets,
		duration = P.duration,
		readings = readings,
		mode = c.mode,
		reason = c.reason,
		counted = c.counted,
		moved = c.moved,
		matches = c.matches,
		refuting = c.refuting,
	}
end

local function probeTweenRounding(playerGui)
	if tweenProbe ~= nil then
		return tweenProbe
	end
	local first = probeTweenOnce(playerGui, 1)
	tweenProbe = first
	if first.mode == "not_moving" then
		task.wait(2)
		tweenProbe = probeTweenOnce(playerGui, 2)
		tweenProbe.first_attempt = { mode = first.mode, reason = first.reason, moved = first.moved, readings = #first.readings }
	end
	return tweenProbe
end

-- ctx collects what must be cleaned up if the scenario errors part-way:
-- the recorder, the frame timer, the tweens and the ScreenGui.
local function runScenario(sc, index, playerGui, ctx)
	local gui, objs = buildScenario(sc, playerGui)
	ctx.gui = gui
	waitFrames(3) -- let layout settle before recording

	local runId = string.format("%s-%03d", session, index)
	local camera = workspace.CurrentCamera
	local meta = {
		scenario = sc.id,
		group = sc.group,
		label = sc.label,
		device_class = deviceClass,
		session = session,
		recorder = sc.recorder,
		is_studio = RunService:IsStudio(),
		touch_enabled = UserInputService.TouchEnabled,
		viewport = if camera then { camera.ViewportSize.X, camera.ViewportSize.Y } else { 0, 0 },
		checks = sc.checks or { none = true },
		offset_probe = probeOffsets(),
		tween_offset_probe = tweenProbe,
	}
	local plan = RunnerCore.samplingPlan(samplingMode, sc)
	meta.sampling = { requested = plan.requested, mode = plan.mode, reason = plan.reason, expected_time_base = "frame_step" }
	-- recorder "off" (overhead baseline): no TweenTrace at all, nothing bound
	local rec = nil
	local trackInfo = {}
	if sc.recorder ~= "off" then
		rec = TweenTrace.new({
			maxRows = sc.maxRows or 200000,
			run = runId,
			meta = meta,
			samplingMode = plan.mode,
			engineClock = if plan.engineClock then time else nil,
			probes = plan.probes,
		})
		ctx.rec = rec
		for _, t in sc.track do
			local id = rec:track(objs[t.object], t.props, t.object)
			trackInfo[id] = { object = t.object, props = t.props }
		end
	end
	local function mark(label: string)
		if rec then
			rec:mark(label)
		end
	end

	-- timeline of tween starts and actions, in scenario seconds
	local events = {}
	for _, tw in sc.tweens do
		table.insert(events, { at = tw.start, tween = tw })
	end
	for _, a in sc.actions do
		table.insert(events, { at = a.at, action = a })
	end
	table.sort(events, function(x, y)
		return x.at < y.at
	end)

	local segments, tweens, actionsLog = {}, {}, {}
	ctx.tweens = tweens
	local jitter = nil
	local endAt = Scenarios.endTime(sc)

	local timer = nil
	if sc.frameTimer then
		timer = RunnerCore.newFrameTimer(bindFrameTimer, os.clock)
		ctx.timer = timer
	end
	if rec then
		rec:start()
	end
	local t0 = os.clock()
	mark("scenario_start")
	local nextEvent = 1
	while true do
		local now = os.clock() - t0
		while nextEvent <= #events and events[nextEvent].at <= now do
			local ev = events[nextEvent]
			nextEvent += 1
			if ev.tween then
				local tw = ev.tween
				local inst = objs[tw.object]
				local info = TweenInfo.new(tw.duration, Enum.EasingStyle[tw.style], Enum.EasingDirection[tw.direction], tw.repeatCount or 0, tw.reverses or false, tw.delay)
				local tween = TweenService:Create(inst, info, { [tw.property] = toValue(tw.property, tw.to) })
				local fromActual = encode(inst[tw.property])
				local playT = os.clock()
				local playGt = time()
				local playFrame = if rec then rec.frame else nil
				tween:Play()
				mark("play:" .. tw.id)
				for _, seg in segments do
					if seg.object == tw.object and seg.property == tw.property and seg.superseded_t == nil and seg.cancel_t == nil then
						seg.superseded_t = playT
					end
				end
				tweens[tw.id] = tween
				table.insert(segments, {
					id = tw.id,
					object = tw.object,
					property = tw.property,
					play_t = playT,
					play_gt = playGt,
					play_frame = playFrame,
					from = fromActual,
					to = encode(toValue(tw.property, tw.to)),
					duration = tw.duration,
					style = tw.style,
					direction = tw.direction,
					delay = tw.delay,
					repeat_count = tw.repeatCount or 0,
					reverses = tw.reverses or false,
					expect = tw.expect,
				})
			else
				local a = ev.action
				local at = os.clock()
				if a.kind == "cancel" then
					tweens[a.tween]:Cancel()
					for _, seg in segments do
						if seg.id == a.tween then
							seg.cancel_t = at
						end
					end
					mark("cancel:" .. a.tween)
				elseif a.kind == "busy" then
					mark("busy:" .. a.ms)
					busyWait(a.ms / 1000)
				elseif a.kind == "jitter" then
					jitter = { untilT = at + a.duration, state = a.seed % 2147483646 + 1, minMs = a.minMs, maxMs = a.maxMs }
					mark("jitter_start")
				elseif a.kind == "setVisible" then
					objs[a.object].Visible = a.value
					mark("visible:" .. a.object .. "=" .. tostring(a.value))
				elseif a.kind == "setEnabled" then
					gui.Enabled = a.value
					mark("enabled=" .. tostring(a.value))
				end
				table.insert(actionsLog, { kind = a.kind, t = at })
			end
		end
		if jitter then
			if os.clock() < jitter.untilT then
				-- Park-Miller generator: products stay below 2^53, so the
				-- schedule is identical on every run with the same seed
				jitter.state = (jitter.state * 48271) % 2147483647
				local ms = jitter.minMs + jitter.state % (jitter.maxMs - jitter.minMs + 1)
				busyWait(ms / 1000)
			else
				jitter = nil
				mark("jitter_end")
			end
		end
		if now >= endAt then
			break
		end
		RunService.Heartbeat:Wait()
	end
	mark("scenario_end")
	if rec then
		rec:stop()
	end
	local timing = if timer then timer.stop() else nil
	for _, tween in tweens do
		tween:Cancel()
	end

	local dump = if rec then rec:dump() else RunnerCore.offDump(runId, meta)
	dump.tweens = segments
	dump.actions = if #actionsLog > 0 then actionsLog else nil
	dump.expected_frames = RunnerCore.expectedFrames(dump, trackInfo, segments, engineGetValue)
	dump.expected_frames_frame_step = RunnerCore.expectedFramesFrameStep(dump, trackInfo, segments, engineGetValue)
	dump.expected_time_base = "frame_step"
	dump.frame_timer = timing
	dump.scenario_t0 = t0
	gui:Destroy()
	local chunks = emit(dump, runId)
	print(string.format("TweenTrace: %s done (run %s, %d rows, overflow=%s, %d chunks)", sc.id, runId, #dump.rows, tostring(dump.overflow), chunks))
	return runId, chunks
end

local function main()
	local player = Players.LocalPlayer
	local playerGui = player:WaitForChild("PlayerGui")
	if not game:IsLoaded() then
		game.Loaded:Wait()
	end
	task.wait(1)
	local okProbe, probeErr = pcall(probeTweenRounding, playerGui)
	if not okProbe then
		warn("TweenTrace: tween rounding probe failed: " .. tostring(probeErr))
		tweenProbe = { version = RunnerCore.TWEEN_PROBE.version, readings = {}, mode = "unknown", reason = "probe_error", error = string.sub(tostring(probeErr), 1, 200) }
	end
	local selected = Scenarios.select(groups)
	local n = #selected
	print(RunnerCore.startLine(session, n, deviceClass, groups))
	print(string.format("TweenTrace: session %s, device_class=%s, %d scenarios (%s), sampling=%s, tween rounding=%s", session, deviceClass, n, groups, samplingMode, tostring(tweenProbe and tweenProbe.mode)))
	local totalChunks, failed = 0, 0
	for i, sc in selected do
		local ctx = {}
		print(string.format("TweenTrace: [%d/%d] %s running", i, n, sc.id))
		local ok, runIdOrErr, chunks = pcall(runScenario, sc, i, playerGui, ctx)
		if ok then
			totalChunks += chunks
			print(RunnerCore.progressLine(session, i, n, sc.id, true, runIdOrErr, chunks))
		else
			failed += 1
			warn(string.format("TweenTrace: scenario %s failed: %s", sc.id, tostring(runIdOrErr)))
			-- never leave a sampler or timer bound after a failure
			RunnerCore.cleanup(ctx)
			print(RunnerCore.progressLine(session, i, n, sc.id, false, string.format("%s-%03d", session, i), 0))
		end
		task.wait(0.5)
	end
	print(RunnerCore.doneLine(session, n, totalChunks))
	print(string.format("TweenTrace: session %s finished, %d scenarios, %d failed, %d chunks. You can press Stop.", session, n, failed, totalChunks))
end

if autoRun then
	task.spawn(main)
end
