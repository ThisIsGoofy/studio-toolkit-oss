--!nonstrict
-- Encode/decode: JSON, chunking limits, Unicode-safe boundaries, CRC, and
-- refusal of missing, duplicate and corrupted chunks.
local TweenTrace = require("../src/TweenTrace")
local A = require("./_assert")
local serde = require("@lune/serde")

local T = {}

local function validUtf8(s)
	return utf8.len(s) ~= nil
end

local function sampleDump(label)
	return {
		schema = TweenTrace.SCHEMA,
		run = "run_1",
		meta = { scenario = "durations.linear_0.25", device_class = "desktop-studio", note = label },
		rows = {
			{ "F", 1, 100.0166666, 0.0166666, 0.00001 },
			{ "C", 1, 100.0166666, 1, 1, { 0, 100.5, 0, 200 } },
			{ "M", 1, 100.02, label },
		},
	}
end

T.json_full_precision_and_escapes = function()
	local x = 0.1 + 0.2
	local s = TweenTrace.jsonEncode({ a = x, b = "a b|c\"d\\e\n", c = { 1, 2, 3 }, d = true, e = 3 })
	A.truthy(not string.find(s, "[%s|]"), "no whitespace or pipe in encoded JSON")
	local back = serde.decode("json", s)
	A.eq(back.a, x, "float round-trips exactly")
	A.eq(back.b, "a b|c\"d\\e\n")
	A.eq(#back.c, 3)
	A.eq(back.d, true)
	A.eq(back.e, 3)
	local nf = serde.decode("json", TweenTrace.jsonEncode({ 0 / 0, math.huge, -math.huge }))
	A.eq(nf[1], "NaN", "NaN marked, not dropped")
	A.eq(nf[2], "Infinity")
	A.eq(nf[3], "-Infinity")
end

T.crc32_known_value = function()
	-- standard check value for "123456789"
	A.eq(string.format("%08x", TweenTrace.crc32("123456789")), "cbf43926")
end

T.chunk_roundtrip_unicode_boundaries = function()
	-- Labels of 2-, 3- and 4-byte UTF-8 characters, long enough that chunk
	-- cuts must land in the middle of multi-byte runs at many offsets.
	local pieces = { "café ", "日本語のテスト", "🙂🙂", "ñandú " }
	for shift = 0, 7 do
		local label = string.rep("x", shift) .. string.rep(table.concat(pieces), 60)
		local dump = sampleDump(label)
		local lines = TweenTrace.encode(dump)
		A.truthy(#lines >= 3, "several chunks")
		for _, line in lines do
			A.truthy(#line <= 900, "chunk <= 900 bytes")
			A.truthy(validUtf8(line), "chunk is valid UTF-8 on its own")
			A.truthy(not string.find(line, "%s"), "no whitespace in a chunk")
		end
		A.eq(string.sub(lines[1], 1, 15), "TTRACE|run_1|1/", "prefix")
		local out = TweenTrace.decode(lines)
		local json = out["run_1"]
		A.eq(json, TweenTrace.jsonEncode(dump), "exact JSON text round-trips")
		local back = serde.decode("json", json)
		A.eq(back.rows[3][4], label, "unicode label intact")
		A.eq(back.rows[2][6][2], 100.5)
	end
end

-- Review fix 4: non-ASCII whitespace and line separators never appear raw
-- in a chunk line, and labels holding them round-trip.
T.unicode_spaces_escaped = function()
	for _, cp in TweenTrace.UNICODE_SPACES do
		local label = "a" .. utf8.char(cp) .. "b" .. utf8.char(cp)
		local lines = TweenTrace.encode(sampleDump(label))
		for _, l in lines do
			A.truthy(not string.find(l, utf8.char(cp), 1, true), string.format("U+%04X escaped", cp))
		end
		local back = serde.decode("json", TweenTrace.decode(lines)["run_1"])
		A.eq(back.rows[3][4], label, string.format("U+%04X round-trips", cp))
	end
	A.eq(#TweenTrace.UNICODE_SPACES, 19, "the 19 code points of the review list")
end

T.small_limit_many_chunks = function()
	local dump = sampleDump(string.rep("é", 400))
	local lines = TweenTrace.encode(dump, { limit = 60 })
	A.truthy(#lines > 20, "many chunks, multi-digit totals")
	for _, l in lines do
		A.truthy(#l <= 60, "respects custom limit")
		A.truthy(validUtf8(l))
	end
	-- surrounding text in the log line is ignored
	local noisy = {}
	for i, l in lines do
		noisy[i] = "12:00:00.000  " .. l .. "  -  Client - Runner:10"
	end
	-- shuffled order is fine
	local rev = {}
	for i = #noisy, 1, -1 do
		table.insert(rev, noisy[i])
	end
	A.eq(TweenTrace.decode(rev)["run_1"], TweenTrace.jsonEncode(dump))
end

T.decode_rejects_missing = function()
	local lines = TweenTrace.encode(sampleDump(string.rep("a", 3000)))
	table.remove(lines, 2)
	A.raises(function()
		TweenTrace.decode(lines)
	end, "missing chunk")
	local noTrailer = TweenTrace.encode(sampleDump(string.rep("a", 3000)))
	table.remove(noTrailer, #noTrailer)
	A.raises(function()
		TweenTrace.decode(noTrailer)
	end, "missing chunk")
end

T.decode_rejects_duplicate = function()
	local lines = TweenTrace.encode(sampleDump(string.rep("a", 3000)))
	table.insert(lines, lines[1])
	A.raises(function()
		TweenTrace.decode(lines)
	end, "duplicate")
end

T.decode_rejects_corrupted = function()
	local lines = TweenTrace.encode(sampleDump(string.rep("a", 3000)))
	-- flip one payload character of chunk 2, keeping the length
	local l = lines[2]
	local pos = #l - 5
	local c = string.sub(l, pos, pos)
	local repl = if c == "a" then "b" else "a"
	lines[2] = string.sub(l, 1, pos - 1) .. repl .. string.sub(l, pos + 1)
	A.raises(function()
		TweenTrace.decode(lines)
	end, "checksum")
end

T.encode_rejects_bad_run_id = function()
	A.raises(function()
		TweenTrace.encode({ run = "bad id|x" })
	end, "run id")
end

return T
