--!strict
-- Collects warnings grouped by (code, message), so a property that fails on
-- 50,000 instances gives one warning with a count and sample paths.
-- Each group carries a severity: "info" for expected, low-value notices
-- (UNSET_PROPERTY), "warning" for everything else.

local json = require("./json")

local SAMPLE = 20
local INFO_CODES = { UNSET_PROPERTY = true }

export type Collector = {
	add: (self: Collector, code: string, message: string, path: string?, extra: { [string]: any }?) -> (),
	list: (self: Collector) -> { any },
	total: (self: Collector) -> number,
}

local warnings = {}

function warnings.new(): Collector
	local groups: { [string]: any } = {}
	local order: { any } = {}
	local count = 0
	local self = {} :: any

	function self.add(_: any, code: string, message: string, path: string?, extra: { [string]: any }?)
		count += 1
		local key = code .. "\0" .. message
		local g = groups[key]
		if not g then
			g = {
				code = code,
				severity = if INFO_CODES[code] then "info" else "warning",
				message = message,
				count = 0,
				paths = json.array(),
				paths_truncated = false,
			}
			if extra then
				for k, v in extra do
					g[k] = v
				end
			end
			groups[key] = g
			table.insert(order, g)
		end
		g.count += 1
		if path ~= nil then
			if #g.paths < SAMPLE then
				table.insert(g.paths, path)
			else
				g.paths_truncated = true
			end
		end
	end

	function self.list(_: any): { any }
		return json.array(table.clone(order))
	end

	function self.total(_: any): number
		return count
	end

	return self :: Collector
end

return warnings
