--!nonstrict
-- Prints the runtime kit's CLEASE lines from an offline run on the fake
-- engine, for the parser's interop test. Not a Play-mode result.
-- Usage (from luau/camera-lease): lune run tests/emit_kit_sample.luau [sabotage]
local process = require("@lune/process")
local CL = require("../src/CameraLease")
local Fake = require("./_fake")
local FakeEnv = require("./_fake_env")
local RunnerCore = require("../kit/RunnerCore")

-- the measured real-engine respawn order (Studio 0.751): the new Humanoid
-- lands a frame after CharacterAdded, the camera scripts adopt it a frame later
local engine = Fake.new({ defaultCameraAdopts = true })
CL._resetForTests(engine.adapter)
local env = FakeEnv.new(engine, { humanoidDelayFrames = 1 })
env.emit = function(line)
	-- the way Studio's Output shows it with timestamps and context turned on
	print("12:00:00.000  " .. line .. "  -  Client - CameraLeaseKitRunner:1")
end
local runWith = CL
if process.args[1] == "sabotage" then
	-- the respawn case fails: the server never respawns the character
	env.requestRespawn = function()
		return false
	end
end
RunnerCore.run(runWith, env, { session = "lune-offline" })
