--!strict
-- Default heuristic thresholds for `stats`. These are configuration, not
-- truth: override any of them with --threshold name=value.

return {
	thresholds = {
		parts = 10000,
		particle_emitters = 200,
		lights = 100,
		unanchored_top_level_parts = 0,
	},
}
