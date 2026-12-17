--!nonstrict
-- OFFLINE indication only: per-frame cost of the TweenTrace core under Lune
-- (not Roblox), with 10/50/200 tracked UDim2 properties on fake instances.
-- Usage (from luau/tweentrace): lune run tests/bench_recorder.luau [frames]
local TweenTrace = require("../src/TweenTrace")
local Fake = require("./_fake")
local roblox = require("@lune/roblox")
local process = require("@lune/process")
local serde = require("@lune/serde")

local FRAMES = tonumber(process.args[1]) or 3000
local WARMUP = 200

local function bench(n: number, changing: boolean)
	local adapter = Fake.adapter()
	local rec = TweenTrace.new({ maxRows = 10_000_000, adapter = adapter, run = "bench" })
	local insts = {}
	for i = 1, n do
		insts[i] = Fake.instance("Dot" .. i, { Position = roblox.UDim2.new(0, i, 0, i) })
		rec:track(insts[i], { "Position" })
	end
	rec:start()
	for f = 1, WARMUP + FRAMES do
		if changing then
			for i, inst in insts do
				inst.props.Position = roblox.UDim2.new(0, i + f * 0.5, 0, i)
			end
		end
		adapter.step(1 / 60)
	end
	rec:stop()
	-- drop the warm-up frames from the statistics
	local cb = {}
	for _, row in rec.rows do
		if row[1] == "F" and row[2] > WARMUP then
			table.insert(cb, row[5])
		end
	end
	table.sort(cb)
	local sum = 0
	for _, c in cb do
		sum += c
	end
	local mean = sum / #cb
	local s = rec:stats()
	return {
		tracked_properties = n,
		values_change_every_frame = changing,
		frames = #cb,
		mean_us = mean * 1e6,
		p95_us = cb[math.ceil(0.95 * #cb)] * 1e6,
		max_us = cb[#cb] * 1e6,
		mean_us_per_property = mean * 1e6 / n,
		rows = s.rows,
		bytes_estimated = s.bytes_estimated,
	}
end

-- Dump size for a 5 s run at 60 fps with 200 properties changing every frame
-- (the shape of the overhead.props_200 scenario), and the Lune encode time.
local function dumpSize()
	local clock = Fake.clock(1000.0)
	local adapter = Fake.adapter()
	local rec = TweenTrace.new({ maxRows = 10_000_000, adapter = adapter, clock = clock.read, run = "size" })
	local insts = {}
	for i = 1, 200 do
		insts[i] = Fake.instance("Dot" .. i, { Position = roblox.UDim2.new(0, i, 0, i) })
		rec:track(insts[i], { "Position" })
	end
	rec:start()
	for f = 1, 300 do
		clock.advance(1 / 60 + (f % 7) * 1e-5)
		for i, inst in insts do
			inst.props.Position = roblox.UDim2.new(0, 10 + i + f % 15, 0, 60 + i)
		end
		adapter.step(1 / 60)
	end
	rec:stop()
	local d = rec:dump()
	local t0 = os.clock()
	local lines = TweenTrace.encode(d)
	local encodeS = os.clock() - t0
	local bytes = 0
	for _, l in lines do
		bytes += #l
	end
	return { rows = #d.rows, chunk_lines = #lines, chunk_bytes = bytes, bytes_estimated = d.stats.bytes_estimated, encode_seconds_lune = encodeS }
end

local results = {}
for _, n in { 10, 50, 200 } do
	table.insert(results, bench(n, true))
	table.insert(results, bench(n, false))
end
print(serde.encode("json", {
	label = "Lune 0.10.5 offline indication, NOT Roblox",
	note = "fake instances; the Roblox cost of reading engine properties is not included",
	frames_per_case = FRAMES,
	results = results,
	dump_size_200_props_300_frames = dumpSize(),
}, true))
