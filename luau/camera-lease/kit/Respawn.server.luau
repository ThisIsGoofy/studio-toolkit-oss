--!nonstrict
--[[
CameraLease runtime kit: Script (ServerScriptService.CameraLeaseKitServer).

Test-only helper for the respawn cases. When the kit's RemoteEvent fires it
changes THAT player's character (server-only APIs), at most once every
MIN_GAP seconds per player. It exists only in the kit's own new place.

	FireServer()                 Player:LoadCharacter()                     (kit 0.2.0)
	FireServer("double")         LoadCharacter twice back to back           (kit 0.3.0)
	FireServer("slow", seconds)  a copy of the character WITHOUT its Humanoid
	                             becomes Player.Character; the Humanoid is put
	                             back `seconds` later (at most MAX_WITHHOLD).
	                             Models the measured Studio 0.751 order: the new
	                             character exists on the client before its
	                             Humanoid. The copy is made before it is ever
	                             parented, so the client never sees the Humanoid
	                             early.
	FireServer("clear")          Player.Character = nil, the old one destroyed
]]
local Players = game:GetService("Players")
local ReplicatedStorage = game:GetService("ReplicatedStorage")

local kit = ReplicatedStorage:WaitForChild("CameraLeaseKit")
local remote = kit:WaitForChild("CameraLeaseKitRespawn")

local MIN_GAP = 0.05
local MAX_WITHHOLD = 4
local last = {}

local function slowRespawn(player, seconds)
	local old = player.Character
	if old == nil then
		player:LoadCharacter()
		old = player.Character
		if old == nil then
			return
		end
	end
	old.Archivable = true
	local copy = old:Clone()
	old.Archivable = false
	if copy == nil then
		return
	end
	local humanoid = copy:FindFirstChildOfClass("Humanoid")
	if humanoid then
		humanoid.Parent = nil
	end
	player.Character = copy
	copy.Parent = workspace
	old:Destroy()
	task.delay(seconds, function()
		if humanoid and copy.Parent ~= nil and player.Character == copy then
			humanoid.Parent = copy
		end
	end)
end

remote.OnServerEvent:Connect(function(player, mode, seconds)
	local now = os.clock()
	if last[player] and now - last[player] < MIN_GAP then
		return
	end
	last[player] = now
	if mode == nil then
		player:LoadCharacter()
	elseif mode == "double" then
		player:LoadCharacter()
		player:LoadCharacter()
	elseif mode == "slow" then
		local s = if type(seconds) == "number" and seconds == seconds then math.clamp(seconds, 0, MAX_WITHHOLD) else 2
		slowRespawn(player, s)
	elseif mode == "clear" then
		local character = player.Character
		player.Character = nil
		if character then
			character:Destroy()
		end
	end
end)

Players.PlayerRemoving:Connect(function(player)
	last[player] = nil
end)
