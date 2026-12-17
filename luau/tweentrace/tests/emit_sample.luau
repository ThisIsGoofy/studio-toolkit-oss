--!nonstrict
-- Writes chunk lines of one dump made by the REAL recorder (fake clock and a
-- fake instance) to out/<name>.txt, for the Python cross-language test.
-- Usage (from luau/tweentrace): lune run tests/emit_sample.luau out/<name>.txt
local fs = require("@lune/fs")
local process = require("@lune/process")
local roblox = require("@lune/roblox")
local TweenTrace = require("../src/TweenTrace")
local RunnerCore = require("../kit/RunnerCore")
local Fake = require("./_fake")

local target = process.args[1]
assert(target and string.match(target, "^out/[%w_%-]+%.txt$"), "output must be out/<name>.txt")

local clock = Fake.clock(200.0)
local adapter = Fake.adapter()
-- the runner's offset rounding probe, run against Lune's UDim2
local probeValue = nil
local offsetProbe = RunnerCore.probeRounding(function(x)
	probeValue = roblox.UDim2.new(0, x, 0, 0)
end, function()
	return probeValue.X.Offset
end)
-- the runner's v2 tween rounding probe (RunnerCore.TWEEN_PROBE), run against
-- Lune's UDim2: the sample below writes its "tween" values through UDim2.new,
-- so that is the tween path here. 60 fps, Play() 4 ms after a render step, the
-- value of frame k at the previous frame's time (the frame_step model).
local tweenProbe
do
	local P = RunnerCore.TWEEN_PROBE
	local samples, t, anchor, prev = {}, 50.0, nil, nil
	local playT = 50.0 + 5 / 60 + 0.004
	for k = 0, 75 do
		local s = { t }
		for i, tgt in P.targets do
			local x = 0
			if t > playT and prev ~= nil then
				anchor = anchor or 50.0 + 5 / 60
				x = tgt * math.clamp((prev - anchor) / P.duration, 0, 1)
			end
			s[i + 1] = roblox.UDim2.new(0, x, 0, 0).X.Offset
		end
		table.insert(samples, s)
		prev = t
		t += 1 / 60
	end
	local readings = RunnerCore.tweenProbeReadings(samples, playT)
	local probe = { version = P.version, targets = P.targets, duration = P.duration, readings = readings }
	probe.mode = RunnerCore.classifyTweenProbe(probe).mode
	tweenProbe = probe
end

local rec = TweenTrace.new({ clock = clock.read, adapter = adapter, run = "lune-interop-1", meta = {
	scenario = "durations.linear_0.50",
	group = "durations",
	device_class = "desktop-studio",
	session = "lune",
	is_studio = true,
	offset_probe = offsetProbe,
	tween_offset_probe = tweenProbe,
	label = "interop café 日本 🙂" .. utf8.char(0x2028) .. utf8.char(0x00A0) .. utf8.char(0x3000) .. "end",
} })
local box = Fake.instance("Box", { Position = roblox.UDim2.new(0, 100, 0, 200) })
rec:track(box, { "Position" }, "Box")
rec:start()

local DT, DURATION, PLAY_FRAME, FRAMES = 1 / 60, 0.5, 10, 60
local playT = nil
for f = 1, FRAMES do
	clock.advance(DT)
	if playT then
		local a = math.clamp((clock.now - playT) / DURATION, 0, 1)
		box.props.Position = roblox.UDim2.new(0, 100 + 400 * a, 0, 200)
	end
	adapter.step(DT)
	if f == PLAY_FRAME then
		playT = clock.now + 0.004
		rec:mark("play:t1")
	end
end
rec:stop()

local dump = rec:dump()
dump.tweens = { {
	id = "t1", object = "Box", property = "Position", play_t = playT, from = { 0, 100, 0, 200 }, to = { 0, 500, 0, 200 },
	duration = DURATION, style = "Linear", direction = "In", delay = 0, repeat_count = 0, reverses = false, expect = true,
} }
-- per-frame engine expectation, through the runner's own code path, with a
-- Linear stand-in for TweenService:GetValue
dump.expected_frames = RunnerCore.expectedFrames(dump, { [1] = { object = "Box", props = { "Position" } } }, dump.tweens, function(alpha)
	return alpha
end)

local lines = TweenTrace.encode(dump)
-- the runner's control lines around the chunks, as one finished session
local session = "lune-interop"
local printed = { RunnerCore.startLine(session, 1, "desktop-studio", "all") }
for _, l in lines do
	table.insert(printed, l)
end
table.insert(printed, RunnerCore.progressLine(session, 1, 1, "interop.linear", true, "lune-interop-1", #lines))
table.insert(printed, RunnerCore.doneLine(session, 1, #lines))
local out = {}
for i, l in printed do
	table.insert(out, string.format("10:00:00.%03d  %s  -  Client - TweenTraceRunner:1", i, l))
end
if not fs.isDir("out") then
	fs.writeDir("out")
end
fs.writeFile(target, table.concat(out, "\n") .. "\n")
print(string.format("emit_sample: %d chunks, play_t=%.17g", #lines, playT))
