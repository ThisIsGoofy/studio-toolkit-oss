--!nonstrict
-- Prints one simulated kit session the way Studio 0.751 logs prints
-- ("<time>,<num>,<hex>,<num> [FLog::CreatorOutput] <text>"), for the parser's
-- end-to-end test (kit/test_parse_kit.py). Not a test module itself.
--   lune run tests/test_kit_emit.luau [startValue]
local fs = require("@lune/fs")
local luau = require("@lune/luau")
local process = require("@lune/process")
local Fakes = require("./test_kit_fakes")
local Motion = require("../src/Motion")
local RunnerCore = require("../kit/RunnerCore")

local tokens = luau.load(fs.readFile("kit/MotionTokens.luau"), { debugName = "MotionTokens" })()
local env, engine = Fakes.env({ startValue = process.args[1] or "delay_end", engineVersion = "0.751.0.7510000" })
local session = "e2e0e2e0"
local passed, failed = RunnerCore.run(Motion, tokens, env, { session = session })
local P = "2026-12-16T10:00:00.000Z,1.000000,6f0c,6 [FLog::CreatorOutput] "
print(P .. "MotionSpecsKit: session " .. session .. " starting (studio)")
for _, line in engine.lines do
	print(P .. line)
end
print(P .. string.format("MotionSpecsKit: session %s finished: %d passed, %d failed", session, passed, failed))
