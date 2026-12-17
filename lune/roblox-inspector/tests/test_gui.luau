--!strict
local roblox = require("@lune/roblox")
local lib = require("./lib")

local R = "tig.inspect-result/v0"

-- Ground truth: the GUI spec the fixture is built from.
local OBJECTS = {
	{ path = "Panel", class = "Frame", pos = { 0.5, -100, 0.25, 10 }, size = { 0.4, 0, 0.5, 20 }, anchor = { 0.5, 0.5 }, z = 3, order = 2, visible = true, mods = { { "UIListLayout", "Layout" }, { "UIAspectRatioConstraint", "Ratio" } } },
	{ path = "Panel.Title", class = "TextLabel", pos = { 0, 4, 0, 4 }, size = { 1, -8, 0, 30 }, anchor = { 0, 0 }, z = 4, order = 1, visible = true, mods = {} },
	{ path = "Panel.Hint", class = "TextLabel", pos = { 0, 0, 1, -24 }, size = { 1, 0, 0, 24 }, anchor = { 0, 1 }, z = 4, order = 2, visible = false, mods = {} },
	{ path = "Panel.Buttons", class = "Frame", pos = { 0, 0, 0.5, 0 }, size = { 1, 0, 0.3, 0 }, anchor = { 0, 0 }, z = 1, order = 3, visible = true, mods = { { "UIGridLayout", "Grid" }, { "UIScale", "Shrink" } } },
	{ path = "Panel.Buttons.Play", class = "TextButton", pos = { 0, 0, 0, 0 }, size = { 0, 120, 0, 40 }, anchor = { 0, 0 }, z = 5, order = 1, visible = true, mods = {} },
	{ path = "Panel.Buttons.Shop", class = "ImageButton", pos = { 0, 130, 0, 0 }, size = { 0, 120, 0, 40 }, anchor = { 0, 0 }, z = 5, order = 2, visible = true, mods = {} },
}

local function build(path: string)
	local dm = roblox.Instance.new("DataModel")
	local sg = dm:GetService("StarterGui")
	local ws = dm:GetService("Workspace")
	local main = lib.new("ScreenGui", sg, { Name = "Main" })
	lib.new("UIScale", main, { Name = "RootScale", Scale = 1.25 })
	local byPath: { [string]: any } = {}
	for _, o in OBJECTS do
		local parentPath = string.match(o.path, "^(.*)%.[^%.]+$")
		local name = string.match(o.path, "([^%.]+)$") :: string
		local parent = if parentPath then byPath[parentPath] else main
		local inst = lib.new(o.class, parent, {
			Name = name,
			Position = roblox.UDim2.new(o.pos[1], o.pos[2], o.pos[3], o.pos[4]),
			Size = roblox.UDim2.new(o.size[1], o.size[2], o.size[3], o.size[4]),
			AnchorPoint = roblox.Vector2.new(o.anchor[1], o.anchor[2]),
			ZIndex = o.z,
			LayoutOrder = o.order,
			Visible = o.visible,
		})
		for _, m in o.mods do
			lib.new(m[1], inst, { Name = m[2] })
		end
		byPath[o.path] = inst
	end
	-- A non-GUI child must not be listed as an object.
	lib.new("Folder", byPath.Panel, { Name = "NotGui" })
	local part = lib.new("Part", ws, { Name = "Sign" })
	local bb = lib.new("BillboardGui", part, { Name = "Tag" })
	lib.new("TextLabel", bb, { Name = "Label" })
	local sf = lib.new("SurfaceGui", part, { Name = "Face", Enabled = false })
	lib.new("Frame", sf, { Name = "Back" })
	lib.writePlace(path, dm)
end

local tests = {}

tests.gui_tree = function()
	local path = lib.gen("gui_tree.rbxlx")
	build(path)
	local r = lib.run({ "gui", path, "--json" })
	lib.eq(r.code, 0, "exit")
	lib.oneObject(r, R, "gui json")
	local res = r.json.result
	lib.eq(res.gui_count, 3, "three gui roots")
	local main = lib.findBy(res.guis, "path", "StarterGui.Main")
	lib.check(main ~= nil, "ScreenGui found")
	assert(main)
	lib.eq(main.class, "ScreenGui", "class")
	lib.eq(#main.modifiers, 1, "ScreenGui modifier count")
	lib.eq(main.modifiers[1].name, "RootScale", "UIScale name")
	lib.eq(main.modifiers[1].class, "UIScale", "UIScale class")
	lib.eq(#main.objects, #OBJECTS, "object count (Folder and modifiers excluded)")
	for i, o in OBJECTS do
		local got = main.objects[i]
		local full = "StarterGui.Main." .. o.path
		lib.eq(got.path, full, "pre-order position " .. i)
		lib.eq(got.class, o.class, "class " .. o.path)
		local _, dots = string.gsub(o.path, "%.", "")
		lib.eq(got.depth, dots + 1, "depth " .. o.path)
		lib.near(got.position.x.scale, o.pos[1], 1e-6, "pos x scale " .. o.path)
		lib.eq(got.position.x.offset, o.pos[2], "pos x offset " .. o.path)
		lib.near(got.position.y.scale, o.pos[3], 1e-6, "pos y scale " .. o.path)
		lib.eq(got.position.y.offset, o.pos[4], "pos y offset " .. o.path)
		lib.near(got.size.x.scale, o.size[1], 1e-6, "size x scale " .. o.path)
		lib.eq(got.size.x.offset, o.size[2], "size x offset " .. o.path)
		lib.near(got.size.y.scale, o.size[3], 1e-6, "size y scale " .. o.path)
		lib.eq(got.size.y.offset, o.size[4], "size y offset " .. o.path)
		lib.near(got.anchor_point[1], o.anchor[1], 1e-6, "anchor x " .. o.path)
		lib.near(got.anchor_point[2], o.anchor[2], 1e-6, "anchor y " .. o.path)
		lib.eq(got.z_index, o.z, "zindex " .. o.path)
		lib.eq(got.layout_order, o.order, "layout order " .. o.path)
		lib.eq(got.visible, o.visible, "visible " .. o.path)
		lib.eq(#got.modifiers, #o.mods, "modifier count " .. o.path)
		for j, m in o.mods do
			lib.eq(got.modifiers[j].class, m[1], "modifier class " .. o.path)
			lib.eq(got.modifiers[j].name, m[2], "modifier name " .. o.path)
		end
	end
	local face = lib.findBy(res.guis, "path", "Workspace.Sign.Face")
	lib.check(face ~= nil and face.enabled == false and #face.objects == 1, "SurfaceGui disabled with one object")
	local tag = lib.findBy(res.guis, "path", "Workspace.Sign.Tag")
	lib.check(tag ~= nil and tag.class == "BillboardGui" and tag.objects[1].class == "TextLabel", "BillboardGui tree")

	-- --path on the gui and --limit
	local r2 = lib.run({ "gui", path, "--path", "StarterGui.Main", "--limit", "2", "--json" })
	lib.eq(r2.code, 0, "limit exit")
	lib.eq(r2.json.result.gui_count, 1, "only the ScreenGui under --path")
	lib.eq(#r2.json.result.guis[1].objects, 2, "limit applied")
	lib.eq(r2.json.result.truncated, true, "truncated flagged")
	lib.check(lib.findBy(r2.json.warnings, "code", "LIMIT_REACHED") ~= nil, "LIMIT_REACHED warning")
end

return tests
