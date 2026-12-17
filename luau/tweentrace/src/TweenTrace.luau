--!nonstrict
--[[
TweenTrace: GUI property timeline recorder (feasibility kit, v0).

Two layers:
  * an engine-agnostic CORE (this table's methods), which only talks to an
    "adapter" and a clock; it runs unchanged under Lune with fake instances;
  * a Roblox ADAPTER (TweenTrace.robloxAdapter), created lazily, so requiring
    this module never touches Roblox globals.

Sampling point (Roblox adapter): RunService:BindToRenderStep with priority
Enum.RenderPriority.Last.Value. Render-step callbacks run once per rendered
frame, before the frame is drawn. Binding at the "Last" priority runs the
sampler after the camera, character and other render-step bindings of lower
priority, so the values read are the ones about to be drawn. Whether the
engine advances tweens before or after this point inside one frame is NOT
documented on the RunService page (checked 2026-12-16); it is one of the
things the attended Studio session measures (INFERRED, not VERIFIED).

Two clocks are recorded on every frame row:
  * t  = opts.clock() (os.clock by default) read at the start of the callback.
         Roblox documents os.clock as a high-precision timer (about 1 us)
         intended for benchmarking (create.roblox.com, "os" library page; a
         re-check of that page could not be fetched on 2026-12-16: verify).
         It is the same timer the runner uses for Play()/Cancel() times, so
         all kit times share one base. It is not the engine's frame clock;
  * dt = the delta-time argument the engine passes to the render-step
         callback: the engine's own render frame delta. It is not derived from
         os.clock, may be smoothed or clamped by the engine, and is not
         guaranteed to equal the difference of successive t values. The
         analyzer reports both.

Optional third clock (opts.engineClock, the runner passes Roblox's time()):
  * gt = the engine's game clock read right after t, written as a 6th column
         of every frame row. It is an independent reference for the engine's
         own frame time base (the tween clock); the analyzer compares it with
         os.clock. Absent (5-column rows) when no engineClock is given.

Optional probes (opts.probes = {event names}, opts.probeTarget = {track, prop}):
  extra read points at other engine events of the same frame (adapter.bindEvent),
  each writing a "P" row with os.clock, the game clock and the probe target's
  value at that moment. They show WHERE in the frame the tween writes the
  value, independently of the main sampler. Probe rows count against maxRows.

Row layout (arrays, so dumps stay small):
  {"F", frame, t, dt, cb[, gt]}  frame row; cb = seconds spent in this callback
  {"P", frame, t, probe, gt, value}  probe read (probe = 1-based index in probes)
  {"C", frame, t, track, prop, value}   changed value (prop = 1-based index)
  {"M", frame, t, label}         marker
  {"G", frame, t, track, reason} instance gone, tracking of it stopped
Values: number | boolean | {xs, xo, ys, yo} (UDim2) | {x, y} (Vector2)
        | {r, g, b} (Color3) | {scale, offset} (UDim).
]]

local TweenTrace = {}
TweenTrace.__index = TweenTrace

TweenTrace.VERSION = "0.0.0"
TweenTrace.SCHEMA = "tig.tweentrace-dump/v0"
TweenTrace.CHUNK_LIMIT = 900
TweenTrace.DERIVED = { EffectiveVisible = true }

export type Adapter = {
	eventName: string,
	read: (inst: any, prop: string) -> any,
	effectiveVisible: ((inst: any) -> boolean)?,
	parentOf: (inst: any) -> any,
	isGone: (inst: any, originalParent: any) -> string?,
	bind: (fn: (dt: number) -> ()) -> () -> (),
	describe: (inst: any) -> string,
	-- optional: binds fn to another engine event by name (probes); returns an
	-- unbind function, or nil when the event is not available
	bindEvent: ((name: string, fn: () -> (), inst: any?, prop: string?) -> (() -> ())?)?,
}

-- ---------------------------------------------------------------- values

local function encodeValue(v: any): (string?, any)
	local ty = typeof(v)
	if ty == "number" then
		return "number", v
	elseif ty == "boolean" then
		return "boolean", v
	elseif ty == "UDim2" then
		return "udim2", { v.X.Scale, v.X.Offset, v.Y.Scale, v.Y.Offset }
	elseif ty == "Vector2" then
		return "vector2", { v.X, v.Y }
	elseif ty == "Color3" then
		return "color3", { v.R, v.G, v.B }
	elseif ty == "UDim" then
		return "udim", { v.Scale, v.Offset }
	end
	return nil, nil
end
TweenTrace.encodeValue = encodeValue

-- Equality for change detection: NaN counts as equal to NaN (per
-- component), so a property that stays NaN is not "changed" every frame.
local function sameScalar(a: any, b: any): boolean
	return a == b or (a ~= a and b ~= b)
end

local function sameValue(a: any, b: any): boolean
	if type(a) == "table" and type(b) == "table" then
		if #a ~= #b then
			return false
		end
		for i = 1, #a do
			if not sameScalar(a[i], b[i]) then
				return false
			end
		end
		return true
	end
	return sameScalar(a, b)
end

-- Approximate JSON size of a row, used for stats().bytes_estimated:
-- integers count their digits, other numbers 18 bytes (%.17g), plus
-- brackets and commas. Escapes in strings are not counted.
local function numBytes(x: number): number
	if x == math.floor(x) and math.abs(x) < 1e15 then
		local a = math.abs(x)
		return (if a < 10 then 1 else math.floor(math.log10(a)) + 1) + (if x < 0 then 1 else 0)
	end
	return 18
end

local function estimateRowBytes(row: { any }): number
	local n = 1 + #row -- brackets and commas
	for _, x in row do
		local tx = type(x)
		if tx == "number" then
			n += numBytes(x)
		elseif tx == "string" then
			n += #x + 2
		elseif tx == "boolean" then
			n += 5
		elseif tx == "table" then
			n += 1 + #x
			for _, y in x do
				n += if type(y) == "number" then numBytes(y) else 5
			end
		end
	end
	return n
end

-- ---------------------------------------------------------------- recorder

function TweenTrace.new(opts: { [string]: any }?)
	local o = opts or {}
	local maxRows = o.maxRows or 200000
	assert(type(maxRows) == "number" and maxRows >= 1 and maxRows == math.floor(maxRows), "TweenTrace.new: maxRows must be a positive integer")
	local self = setmetatable({}, TweenTrace)
	self.maxRows = maxRows
	self.clock = o.clock or os.clock
	self.adapter = o.adapter
	self.run = o.run
	self.meta = o.meta or {}
	self.tracks = {}
	self.rows = {}
	self.frame = 0
	self.running = false
	self.started = false
	self.overflow = false
	self.overflowT = nil
	self.overflowFrame = nil
	self.marksRejected = 0
	self.bytes = 0
	self.unbind = nil
	self.startT = nil
	self.stopT = nil
	self.engineClock = o.engineClock
	if self.engineClock ~= nil then
		assert(type(self.engineClock) == "function", "TweenTrace.new: engineClock must be a function")
	end
	self.samplingMode = o.samplingMode or "render_last"
	assert(type(self.samplingMode) == "string", "TweenTrace.new: samplingMode must be a string")
	self.probeNames = {}
	for i, name in o.probes or {} do
		assert(type(name) == "string", "TweenTrace.new: probe names must be strings")
		self.probeNames[i] = name
	end
	self.probeTarget = o.probeTarget or { track = 1, prop = 1 }
	self.probeUnbinds = {}
	self.probeBound = {}
	self.probeErrors = 0
	return self
end

function TweenTrace:_getAdapter(): Adapter
	if self.adapter == nil then
		self.adapter = TweenTrace.robloxAdapter()
	end
	return self.adapter
end

function TweenTrace:_read(inst: any, prop: string): any
	local adapter = self:_getAdapter()
	if prop == "EffectiveVisible" then
		assert(adapter.effectiveVisible, "adapter has no effectiveVisible")
		return (adapter.effectiveVisible :: any)(inst)
	end
	return adapter.read(inst, prop)
end

-- Validates every property now: an unknown or unsupported property raises
-- here, never later inside the sampling callback.
function TweenTrace:track(inst: any, props: { string }, name: string?): number
	if self.started then
		error("TweenTrace:track: call track() before start()", 2)
	end
	assert(inst ~= nil, "TweenTrace:track: instance is nil")
	assert(type(props) == "table" and #props > 0, "TweenTrace:track: props must be a non-empty list")
	for _, t in self.tracks do
		if t.inst == inst then
			error("TweenTrace:track: instance already tracked", 2)
		end
	end
	local adapter = self:_getAdapter()
	local kinds, derived = {}, {}
	local seen = {}
	for i, prop in props do
		if type(prop) ~= "string" then
			error("TweenTrace:track: property names must be strings", 2)
		end
		if seen[prop] then
			error(string.format("TweenTrace:track: property '%s' listed twice", prop), 2)
		end
		seen[prop] = true
		local ok, value = pcall(function()
			return self:_read(inst, prop)
		end)
		if not ok then
			error(string.format("TweenTrace:track: unknown property '%s' on %s", prop, adapter.describe(inst)), 2)
		end
		local kind = encodeValue(value)
		if kind == nil then
			error(string.format("TweenTrace:track: unsupported value type '%s' for property '%s' on %s", typeof(value), prop, adapter.describe(inst)), 2)
		end
		kinds[i] = kind
		derived[i] = TweenTrace.DERIVED[prop] == true
	end
	local id = #self.tracks + 1
	local copy = table.clone(props)
	self.tracks[id] = {
		id = id,
		inst = inst,
		name = name or adapter.describe(inst),
		props = copy,
		kinds = kinds,
		derived = derived,
		last = {}, -- encoded last values; empty, so the first frame writes a row
		lastRaw = {},
		parent = adapter.parentOf(inst),
		active = true,
	}
	return id
end

-- Appends a row, or trips the overflow: never drops a row silently.
function TweenTrace:_push(row: { any }): boolean
	if #self.rows >= self.maxRows then
		if not self.overflow then
			self.overflow = true
			self.overflowT = self.clock()
			self.overflowFrame = self.frame
			self:_halt()
		end
		return false
	end
	table.insert(self.rows, row)
	self.bytes += estimateRowBytes(row)
	return true
end

function TweenTrace:_step(dt: number)
	if not self.running then
		return
	end
	local clock = self.clock
	local t0 = clock()
	self.frame += 1
	local f = self.frame
	local frameRow = if self.engineClock then { "F", f, t0, dt, 0, self.engineClock() } else { "F", f, t0, dt, 0 }
	if not self:_push(frameRow) then
		return
	end
	self:_sampleTracks(f, t0)
	-- callback cost of this frame, also when the cap tripped mid-frame
	frameRow[5] = clock() - t0
end

-- Samples one track. Returns "overflow" when the row cap tripped. Raw values
-- are compared first (Roblox datatypes compare by value), so an unchanged
-- property costs one read and one comparison, with no allocation.
function TweenTrace:_sampleOne(tr, f: number, t0: number): string?
	local adapter = self.adapter :: Adapter
	local read = adapter.read
	local inst = tr.inst
	local lastRaw, last, derived = tr.lastRaw, tr.last, tr.derived
	for i, prop in tr.props do
		local value
		if derived[i] then
			value = self:_read(inst, prop)
		else
			value = read(inst, prop)
		end
		if lastRaw[i] == nil or value ~= lastRaw[i] then
			local kind, enc = encodeValue(value)
			if kind ~= tr.kinds[i] then
				error("type_changed:" .. prop, 0)
			end
			lastRaw[i] = value
			if last[i] == nil or not sameValue(last[i], enc) then
				if not self:_push({ "C", f, t0, tr.id, i, enc }) then
					return "overflow"
				end
				last[i] = enc
			end
		end
	end
	return nil
end

-- Returns false when the row cap tripped (recording has stopped).
function TweenTrace:_sampleTracks(f: number, t0: number): boolean
	local adapter = self.adapter :: Adapter
	for _, tr in self.tracks do
		if tr.active then
			local reason = adapter.isGone(tr.inst, tr.parent)
			if reason then
				tr.active = false
				if not self:_push({ "G", f, t0, tr.id, reason }) then
					return false
				end
			else
				-- one protected call per instance: a failing read never
				-- crashes the sampler, it ends tracking of that instance
				local ok, res = pcall(self._sampleOne, self, tr, f, t0)
				if not ok then
					tr.active = false
					local msg = tostring(res)
					local why = if string.sub(msg, 1, 13) == "type_changed:" then msg else "read_error:" .. msg
					if not self:_push({ "G", f, t0, tr.id, string.sub(why, 1, 200) }) then
						return false
					end
				elseif res == "overflow" then
					return false
				end
			end
		end
	end
	return true
end

function TweenTrace:start()
	if self.started then
		error("TweenTrace:start: already started (a recorder is single-use)", 2)
	end
	local adapter = self:_getAdapter()
	self.started = true
	self.running = true
	self.startT = self.clock()
	self.unbind = adapter.bind(function(dt: number)
		self:_step(dt)
	end)
	self:_bindProbes(adapter)
end

-- Probe read at another engine event: one row per event occurrence while
-- recording, with os.clock, the game clock and the probe target's value.
function TweenTrace:_probe(index: number)
	if not self.running then
		return
	end
	local t = self.clock()
	local gt = if self.engineClock then self.engineClock() else nil
	local tr = self.tracks[self.probeTarget.track]
	local enc = nil
	if tr and tr.active then
		local ok, value = pcall(self._read, self, tr.inst, tr.props[self.probeTarget.prop])
		if ok then
			local _, e = encodeValue(value)
			enc = e
		else
			self.probeErrors += 1
		end
	end
	self:_push({ "P", self.frame, t, index, gt or "none", if enc == nil then "none" else enc })
end

function TweenTrace:_bindProbes(adapter)
	if #self.probeNames == 0 then
		return
	end
	local tr = self.tracks[self.probeTarget.track]
	local inst = tr and tr.inst
	local prop = tr and tr.props[self.probeTarget.prop]
	for i, name in self.probeNames do
		local unbind = nil
		if adapter.bindEvent then
			local ok, res = pcall(adapter.bindEvent, name, function()
				self:_probe(i)
			end, inst, prop)
			if ok then
				unbind = res
			end
		end
		self.probeBound[i] = unbind ~= nil
		if unbind then
			table.insert(self.probeUnbinds, unbind)
		end
	end
end

function TweenTrace:_halt()
	self.running = false
	if self.stopT == nil then
		self.stopT = self.clock()
	end
	if self.unbind then
		local u = self.unbind
		self.unbind = nil
		u()
	end
	local probes = self.probeUnbinds
	self.probeUnbinds = {}
	for _, u in probes do
		pcall(u)
	end
end

function TweenTrace:stop()
	self:_halt()
end

-- Returns true when the marker row was written; false (and counted in
-- marks_rejected) when the recorder is not running or the cap was reached.
function TweenTrace:mark(label: string): boolean
	assert(type(label) == "string", "TweenTrace:mark: label must be a string")
	assert(utf8.len(label) ~= nil, "TweenTrace:mark: label must be valid UTF-8")
	if not self.running then
		self.marksRejected += 1
		return false
	end
	if not self:_push({ "M", self.frame, self.clock(), label }) then
		self.marksRejected += 1
		return false
	end
	return true
end

local function percentile(sorted: { number }, p: number): number?
	local n = #sorted
	if n == 0 then
		return nil
	end
	local k = math.max(1, math.ceil(p * n))
	return sorted[math.min(k, n)]
end

function TweenTrace:stats()
	local cb = {}
	local sum, maxv = 0, 0
	local framesSeen = 0
	for _, row in self.rows do
		if row[1] == "F" then
			framesSeen += 1
			local c = row[5]
			table.insert(cb, c)
			sum += c
			if c > maxv then
				maxv = c
			end
		end
	end
	table.sort(cb)
	local n = #cb
	return {
		rows = #self.rows,
		max_rows = self.maxRows,
		frames = self.frame,
		frame_rows = framesSeen,
		bytes_estimated = self.bytes,
		overflow = self.overflow,
		callback_seconds = {
			n = n,
			mean = if n > 0 then sum / n else nil,
			p95 = percentile(cb, 0.95),
			max = if n > 0 then maxv else nil,
		},
	}
end

function TweenTrace:dump()
	local tracks = {}
	for _, tr in self.tracks do
		table.insert(tracks, {
			id = tr.id,
			name = tr.name,
			props = table.clone(tr.props),
			kinds = table.clone(tr.kinds),
		})
	end
	local adapter = self.adapter
	local probes = {}
	for i, name in self.probeNames do
		probes[i] = { name = name, bound = self.probeBound[i] == true }
	end
	return {
		schema = TweenTrace.SCHEMA,
		tool = "tweentrace",
		tool_version = TweenTrace.VERSION,
		run = self.run,
		meta = self.meta,
		clock = "os.clock",
		step_event = if adapter then adapter.eventName else "unbound",
		sampling = {
			mode = self.samplingMode,
			main = if adapter then adapter.eventName else "unbound",
			clocks = if self.engineClock then { "os.clock", "engine:time()" } else { "os.clock" },
			frame_row = if self.engineClock then { "F", "frame", "t", "dt", "cb", "gt" } else { "F", "frame", "t", "dt", "cb" },
			probes = probes,
			probe_target = if #self.probeNames > 0 then { track = self.probeTarget.track, prop = self.probeTarget.prop } else nil,
			probe_errors = self.probeErrors,
		},
		started_t = self.startT,
		stopped_t = self.stopT,
		overflow = self.overflow,
		overflow_t = self.overflowT,
		overflow_frame = self.overflowFrame,
		marks_rejected = self.marksRejected,
		tracks = tracks,
		rows = self.rows,
		stats = self:stats(),
	}
end

-- ---------------------------------------------------------------- JSON

local UNICODE_SPACES = { 0x0085, 0x00A0, 0x1680, 0x2028, 0x2029, 0x202F, 0x205F, 0x3000 }
for cp = 0x2000, 0x200A do
	table.insert(UNICODE_SPACES, cp)
end
TweenTrace.UNICODE_SPACES = UNICODE_SPACES

local function jsonString(s: string, out: { string })
	if utf8.len(s) == nil then
		error("TweenTrace JSON: string is not valid UTF-8")
	end
	-- Whitespace and '|' are always escaped, so an encoded payload contains
	-- neither: chunk lines survive Output/log trimming and '|' delimits.
	local escaped = string.gsub(s, '[%c%s"\\|]', function(c: string): string
		if c == '"' then
			return '\\"'
		elseif c == "\\" then
			return "\\\\"
		end
		return string.format("\\u%04x", string.byte(c))
	end)
	-- Non-ASCII whitespace and line separators are escaped too, so no
	-- decoder (Luau %s, Python str.splitlines, log viewers) can split or trim
	-- a chunk on them.
	if string.find(escaped, "[\128-\255]") then
		for _, cp in UNICODE_SPACES do
			local ch = utf8.char(cp)
			if string.find(escaped, ch, 1, true) then
				escaped = string.gsub(escaped, ch, string.format("\\u%04x", cp))
			end
		end
	end
	table.insert(out, '"' .. escaped .. '"')
end

local function jsonValue(v: any, out: { string }, depth: number)
	if depth > 64 then
		error("TweenTrace JSON: nesting too deep")
	end
	local tv = type(v)
	if v == nil then
		table.insert(out, "null")
	elseif tv == "boolean" then
		table.insert(out, if v then "true" else "false")
	elseif tv == "number" then
		-- JSON has no non-finite numbers: they are written as the strings
		-- "NaN", "Infinity", "-Infinity" (never silently as null or 0)
		if v ~= v then
			table.insert(out, '"NaN"')
		elseif v == math.huge then
			table.insert(out, '"Infinity"')
		elseif v == -math.huge then
			table.insert(out, '"-Infinity"')
		elseif v == math.floor(v) and math.abs(v) < 1e15 then
			table.insert(out, string.format("%d", v))
		else
			table.insert(out, string.format("%.17g", v))
		end
	elseif tv == "string" then
		jsonString(v, out)
	elseif tv == "table" then
		local n = #v
		local count = 0
		for _ in v do
			count += 1
		end
		if count == n then
			table.insert(out, "[")
			for i = 1, n do
				if i > 1 then
					table.insert(out, ",")
				end
				jsonValue(v[i], out, depth + 1)
			end
			table.insert(out, "]")
		else
			local keys = {}
			for k in v do
				if type(k) ~= "string" then
					error("TweenTrace JSON: mixed or non-string table keys")
				end
				table.insert(keys, k)
			end
			table.sort(keys)
			table.insert(out, "{")
			for i, k in keys do
				if i > 1 then
					table.insert(out, ",")
				end
				jsonString(k, out)
				table.insert(out, ":")
				jsonValue(v[k], out, depth + 1)
			end
			table.insert(out, "}")
		end
	else
		error("TweenTrace JSON: cannot encode " .. tv)
	end
end

function TweenTrace.jsonEncode(v: any): string
	local out = {}
	jsonValue(v, out, 0)
	return table.concat(out)
end

-- ---------------------------------------------------------------- CRC32

local CRC_TABLE: { number } = {}
for i = 0, 255 do
	local c = i
	for _ = 1, 8 do
		if bit32.band(c, 1) == 1 then
			c = bit32.bxor(0xEDB88320, bit32.rshift(c, 1))
		else
			c = bit32.rshift(c, 1)
		end
	end
	CRC_TABLE[i + 1] = c
end

function TweenTrace.crc32(s: string): number
	local crc = 0xFFFFFFFF
	for i = 1, #s do
		local b = string.byte(s, i)
		crc = bit32.bxor(CRC_TABLE[bit32.band(bit32.bxor(crc, b), 0xFF) + 1], bit32.rshift(crc, 8))
	end
	return bit32.bxor(crc, 0xFFFFFFFF)
end

-- ---------------------------------------------------------------- transport
--[[
Chunk lines (all ASCII except UTF-8 inside JSON strings, never whitespace):
  data:    TTRACE|<run>|<seq>/<total>|<payload>|      seq = 1 .. total-1
  trailer: TTRACE|<run>|<total>/<total>|END:crc32=<8 lower hex>:bytes=<n>:chunks=<total-1>|
The payload pieces concatenate to the dump's JSON text. Every line is at most
CHUNK_LIMIT bytes. A data chunk never ends inside a UTF-8 sequence.
]]

local function isContinuation(b: number?): boolean
	return b ~= nil and b >= 0x80 and b < 0xC0
end

local function validRun(run: any): boolean
	return type(run) == "string" and #run >= 1 and #run <= 64 and string.match(run, "^[%w_%-]+$") ~= nil
end

function TweenTrace.encode(dump: { [string]: any }, opts: { [string]: any }?): { string }
	local o = opts or {}
	local run = o.run or dump.run
	if not validRun(run) then
		error("TweenTrace.encode: run id must be 1-64 chars of [A-Za-z0-9_-]", 2)
	end
	local limit = o.limit or TweenTrace.CHUNK_LIMIT
	local json = TweenTrace.jsonEncode(dump)
	local crc = TweenTrace.crc32(json)
	local digits = 1
	while true do
		-- worst-case prefix with `digits`-wide seq and total, plus the closing '|'
		local overhead = #"TTRACE|" + #run + 1 + digits + 1 + digits + 1 + 1
		local maxPayload = limit - overhead
		if maxPayload < 8 then
			error("TweenTrace.encode: chunk limit too small", 2)
		end
		local pieces = {}
		local pos = 1
		local len = #json
		while pos <= len do
			local cut = math.min(pos + maxPayload - 1, len)
			while cut < len and isContinuation(string.byte(json, cut + 1)) do
				cut -= 1
			end
			assert(cut >= pos, "TweenTrace.encode: cannot split payload")
			table.insert(pieces, string.sub(json, pos, cut))
			pos = cut + 1
		end
		local total = #pieces + 1
		if #tostring(total) <= digits then
			local lines = table.create(total)
			for i, piece in pieces do
				lines[i] = string.format("TTRACE|%s|%d/%d|%s|", run, i, total, piece)
			end
			lines[total] = string.format("TTRACE|%s|%d/%d|END:crc32=%08x:bytes=%d:chunks=%d|", run, total, total, crc, #json, total - 1)
			for _, line in lines do
				assert(#line <= limit, "TweenTrace.encode: internal chunk size error")
			end
			return lines
		end
		digits += 1
	end
end

-- Reassembles chunk lines (any text before "TTRACE|" and after the closing
-- "|" is ignored). Returns {[run] = json}. Raises on missing, duplicate,
-- inconsistent or corrupted chunks: never a partial result.
function TweenTrace.decode(lines: { string }): { [string]: string }
	local runs: { [string]: any } = {}
	for _, line in lines do
		local run, seq, total, payload = string.match(line, "TTRACE|([%w_%-]+)|(%d+)/(%d+)|([^|%s]*)|")
		if run then
			local s, t = tonumber(seq) :: number, tonumber(total) :: number
			local r = runs[run]
			if r == nil then
				r = { total = t, parts = {} }
				runs[run] = r
			end
			if r.total ~= t then
				error(string.format("TTRACE run %s: inconsistent chunk total", run))
			end
			if s < 1 or s > t then
				error(string.format("TTRACE run %s: sequence %d out of range", run, s))
			end
			if r.parts[s] ~= nil then
				error(string.format("TTRACE run %s: duplicate chunk %d", run, s))
			end
			r.parts[s] = payload
		end
	end
	local result = {}
	for run, r in runs do
		for i = 1, r.total do
			if r.parts[i] == nil then
				error(string.format("TTRACE run %s: missing chunk %d of %d", run, i, r.total))
			end
		end
		local trailer = r.parts[r.total]
		local crcHex, bytes, chunks = string.match(trailer, "^END:crc32=(%x+):bytes=(%d+):chunks=(%d+)$")
		if not crcHex then
			error(string.format("TTRACE run %s: bad trailer", run))
		end
		local json = table.concat(r.parts, "", 1, r.total - 1)
		if tonumber(chunks) ~= r.total - 1 or tonumber(bytes) ~= #json then
			error(string.format("TTRACE run %s: size mismatch", run))
		end
		if string.format("%08x", TweenTrace.crc32(json)) ~= string.lower(crcHex) then
			error(string.format("TTRACE run %s: checksum mismatch", run))
		end
		result[run] = json
	end
	return result
end

-- ---------------------------------------------------------------- Roblox adapter

local adapterCount = 0

function TweenTrace.robloxAdapter(): Adapter
	local g: any = game
	local enum: any = Enum
	if g == nil or enum == nil then
		error("TweenTrace: no Roblox engine; pass opts.adapter")
	end
	local RunService = g:GetService("RunService")
	adapterCount += 1
	local bindName = "TweenTraceSampler" .. tostring(adapterCount)
	local priority = enum.RenderPriority.Last.Value
	return {
		eventName = "RunService:BindToRenderStep(priority=Enum.RenderPriority.Last)",
		read = function(inst: any, prop: string): any
			return inst[prop]
		end,
		effectiveVisible = function(inst: any): boolean
			-- the object and every GuiObject ancestor Visible, and the
			-- nearest LayerCollector (ScreenGui) Enabled
			local node = inst
			while node ~= nil do
				if node:IsA("GuiObject") then
					if not node.Visible then
						return false
					end
				elseif node:IsA("LayerCollector") then
					return node.Enabled
				end
				node = node.Parent
			end
			return false
		end,
		parentOf = function(inst: any): any
			return inst.Parent
		end,
		isGone = function(inst: any, originalParent: any): string?
			local p = inst.Parent
			if p == nil then
				return "parent_nil"
			elseif p ~= originalParent then
				return "reparented"
			elseif not inst:IsDescendantOf(g) then
				return "removed_from_game"
			end
			return nil
		end,
		bind = function(fn: (number) -> ()): () -> ()
			RunService:BindToRenderStep(bindName, priority, fn)
			return function()
				RunService:UnbindFromRenderStep(bindName)
			end
		end,
		describe = function(inst: any): string
			return inst:GetFullName()
		end,
		-- Probe events. "RenderStep:First": a render-step binding at the
		-- FIRST priority (before the main Last-priority sampler of the same
		-- frame). "PreAnimation", "PreSimulation", "PostSimulation" (Heartbeat's
		-- successor): RunService signals, documented on the RunService page as
		-- running in that order after rendering in each frame (INFERRED, check
		-- the meta's order from the probe rows themselves). "Changed": the
		-- target property's GetPropertyChangedSignal (under deferred signal
		-- behaviour it fires at the next resumption point, not at the write).
		bindEvent = function(name: string, fn: () -> (), inst: any?, prop: string?): (() -> ())?
			if name == "RenderStep:First" then
				adapterCount += 1
				local n = "TweenTraceProbe" .. tostring(adapterCount)
				RunService:BindToRenderStep(n, enum.RenderPriority.First.Value, function()
					fn()
				end)
				return function()
					RunService:UnbindFromRenderStep(n)
				end
			elseif name == "Changed" then
				if inst == nil or prop == nil then
					return nil
				end
				local conn = inst:GetPropertyChangedSignal(prop):Connect(function()
					fn()
				end)
				return function()
					conn:Disconnect()
				end
			end
			local ok, signal = pcall(function()
				return (RunService :: any)[name]
			end)
			if not ok or typeof(signal) ~= "RBXScriptSignal" then
				return nil
			end
			local conn = signal:Connect(function()
				fn()
			end)
			return function()
				conn:Disconnect()
			end
		end,
	}
end

return TweenTrace
