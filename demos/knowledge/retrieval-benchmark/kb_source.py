"""The demo knowledge base: short original notes about making "Puddle Hop", a fictional,
kid-friendly game where a little frog hops across lily pads in a rainy garden.

Two problems are planted on purpose: one stale note (reviewed long ago) and one broken link.
Everything else is meant to lint clean. Queries are labelled with the note(s) that answer them.
"""
from __future__ import annotations

from pathlib import Path

TODAY = "2026-12-16"
STALE_NOTE = "art/old-palette.md"
BROKEN_LINK_NOTE = "levels/rain-storm-level.md"
BROKEN_TARGET = "levels/thunder-level.md"

# (path, title, status, evidence, reviewed, tags, body)
NOTES = [
    ("design/core-loop.md", "Core loop", "verified", "PLAYED", "2026-12-01", ["design", "loop"],
     "Hop to a lily pad, collect the raindrops on it, reach the big leaf at the end. Each garden takes about "
     "two minutes. Raindrops fill the watering can, and a full can grows a new flower in the home garden."),
    ("design/jump-feel.md", "Jump feel", "verified", "PLAYED", "2026-12-02", ["design", "controls", "jump"],
     "A hop lasts 0.45 seconds from take-off to landing. Holding the button longer does not change the height: "
     "young players found variable jumps confusing. A short squash on landing makes the hop feel soft."),
    ("design/coyote-time.md", "Coyote time and input buffer", "verified", "PLAYED", "2026-12-03",
     ["design", "controls", "jump"],
     "A hop pressed up to 0.1 s after leaving a pad still counts, and a hop pressed 0.12 s before landing is "
     "remembered. Both make the game feel fair to small hands on a phone."),
    ("design/camera.md", "Camera", "verified", "PLAYED", "2026-11-28", ["design", "camera"],
     "The camera looks down at 40 degrees and follows the frog with a gentle lag. It never rotates on its own, "
     "because rotating cameras made testers dizzy."),
    ("design/difficulty-curve.md", "Difficulty curve", "experimental", "SIMULATED", "2026-12-05",
     ["design", "levels", "difficulty"],
     "Gardens 1 to 3 have wide pads close together. From garden 4, some pads sink slowly. Gap width grows by "
     "at most 10 percent per garden so nobody hits a wall."),
    ("design/no-fail-state.md", "Falling in the water", "verified", "PLAYED", "2026-12-04", ["design", "safety"],
     "Falling in is not a game over: the frog paddles back to the last pad with a splash. Players keep their "
     "raindrops. This keeps the game calm for younger children."),
    ("design/rewards.md", "Rewards without chance", "verified", "NOT_TESTED", "2026-12-06",
     ["design", "rewards", "economy"],
     "Every reward is shown before it is earned: finishing a garden always gives the same flower. There are no "
     "random prize boxes and nothing is sold for real money."),
    ("design/friends.md", "Friendly characters", "experimental", "SIMULATED", "2026-12-07",
     ["design", "characters"],
     "Shelly the snail gives tips at the start of each garden. The dragonfly shows the way to hidden raindrops. "
     "No character is ever scary or mean."),
    ("controls/phone-controls.md", "Phone controls", "verified", "EMULATOR", "2026-12-08",
     ["controls", "mobile", "ui"],
     "One big hop button on the right, a joystick on the left. The hop button is at least 120 pixels wide on "
     "a phone so it is easy to hit with a thumb."),
    ("controls/keyboard-controls.md", "Keyboard and gamepad", "verified", "PLAYED", "2026-12-08",
     ["controls", "desktop"],
     "Space or the A button hops; arrow keys, WASD or the left stick move. All three schemes are shown in the "
     "tutorial with pictures, not words."),
    ("ui/hud.md", "HUD layout", "verified", "PLAYED", "2026-12-09", ["ui", "hud"],
     "Top left: raindrop counter. Top right: pause. Nothing else stays on screen while hopping, so the pads "
     "are never hidden."),
    ("ui/button-sizes.md", "Button sizes", "production", "PLAYED", "2026-12-09", ["ui", "mobile", "accessibility"],
     "Every touch target is at least 48 by 48 points with 8 points of space around it. Small buttons caused "
     "mis-taps in the first phone test."),
    ("ui/text-readability.md", "Text readability", "verified", "PLAYED", "2026-12-10", ["ui", "accessibility"],
     "Short words, large rounded system font, dark text on light panels. Any important idea also has an icon "
     "for children who are still learning to read."),
    ("ui/pause-menu.md", "Pause menu", "verified", "PLAYED", "2026-12-10", ["ui", "menus"],
     "Pause shows three buttons: keep hopping, restart garden, home. Sound effect volume is a slider here too."),
    ("art/color-palette.md", "Colour palette", "verified", "PLAYED", "2026-12-11", ["art", "color"],
     "Soft greens for pads, blue-grey water, warm yellow for raindrops. Collectibles are always the brightest "
     "thing on screen so they read at a glance."),
    ("art/old-palette.md", "Old colour palette", "outdated", "NOT_TESTED", "2026-05-02", ["art", "color"],
     "The first palette used dark purple water. It was replaced because the frog was hard to see. Kept for "
     "history only.\n\nsuperseded"),
    ("art/frog-model.md", "Frog model", "verified", "PLAYED", "2026-12-11", ["art", "characters"],
     "The frog is a round, low-poly shape with big eyes and a tiny backpack. Its silhouette stays readable at "
     "phone size."),
    ("art/lily-pads.md", "Lily pads", "verified", "PLAYED", "2026-12-12", ["art", "levels"],
     "Safe pads are round and bright green. Sinking pads have a lighter centre and ripple a second before they "
     "sink, so the danger is visible."),
    ("art/rain-effect.md", "Rain effect", "experimental", "SIMULATED", "2026-12-12", ["art", "vfx", "performance"],
     "Rain is a light particle effect with at most 200 drops near the camera. On low-end phones it drops to 60."),
    ("audio/sound-effects-only.md", "Sound effects only", "production", "PLAYED", "2026-12-13",
     ["audio", "rules"],
     "The game uses sound effects only: splashes, soft boings, raindrop plinks and a happy chime on finishing. "
     "There is no background music in any garden."),
    ("audio/hop-sound.md", "Hop sound", "verified", "PLAYED", "2026-12-13", ["audio", "jump"],
     "The hop sound starts on the take-off frame. A test found it 60 ms late once; the sound now plays from "
     "the same event that starts the animation."),
    ("audio/volume-levels.md", "Volume levels", "verified", "PLAYED", "2026-12-13", ["audio", "mix"],
     "All effects are normalised so the splash is never louder than the chime. Peaks stay below -1 dBTP."),
    ("levels/tutorial-garden.md", "Tutorial garden", "verified", "PLAYED", "2026-12-14", ["levels", "tutorial"],
     "The first garden teaches hop, move and collect in under one minute, with Shelly the snail pointing at "
     "each idea. No text walls."),
    ("levels/garden-layouts.md", "Garden layouts", "experimental", "SIMULATED", "2026-12-14", ["levels", "design"],
     "Each garden is a path of 20 to 40 pads with one optional side path holding bonus raindrops."),
    ("levels/rain-storm-level.md", "Rain storm garden", "experimental", "NOT_TESTED", "2026-12-14",
     ["levels", "weather"],
     "Garden 8 has heavier rain and puddles that grow. Its thunder-free sky keeps it calm. The plan for a "
     "darker storm is in [the thunder level](thunder-level.md)."),
    ("levels/hidden-raindrops.md", "Hidden raindrops", "verified", "PLAYED", "2026-12-15", ["levels", "collectibles"],
     "Three hidden raindrops per garden sit behind leaves. The dragonfly hovers near them after a while."),
    ("testing/playtest-plan.md", "Playtest plan", "verified", "PLAYED", "2026-12-15", ["testing", "playtest"],
     "Every week: five players aged 6 to 10 play two gardens each, on a phone and on a computer. We watch and "
     "write down where they get stuck, without helping."),
    ("testing/phone-testing.md", "Testing on phones", "verified", "EMULATOR", "2026-12-15", ["testing", "mobile"],
     "Check every screen on a small phone, a large phone and a tablet. The hop button and the pause button "
     "must never overlap the raindrop counter."),
    ("testing/performance-budget.md", "Performance budget", "experimental", "SIMULATED", "2026-12-15",
     ["testing", "performance"],
     "Target 60 frames per second on mid-range phones and 30 on old ones. Each garden has a part budget of "
     "3,000 parts."),
    ("testing/bug-triage.md", "Bug triage", "verified", "NOT_TESTED", "2026-12-15", ["testing", "process"],
     "Bugs that stop a child from finishing a garden are fixed first, then anything that feels unfair, then "
     "looks."),
    ("safety/kid-friendly-rules.md", "Kid-friendly rules", "production", "PLAYED", "2026-12-16",
     ["safety", "rules"],
     "Nothing scary, no violence, no chance-based purchases, no chat with strangers. Every new idea is "
     "checked against this list first."),
    ("safety/chat-and-friends.md", "Chat and friends", "verified", "NOT_TESTED", "2026-12-16", ["safety", "social"],
     "Players can wave and use preset happy emotes. There is no free-text chat in the gardens."),
    ("tech/save-data.md", "Saving progress", "verified", "PLAYED", "2026-12-16", ["tech", "saving"],
     "Progress saves when a garden is finished and when the player leaves. A failed save retries three times "
     "and keeps the last good copy."),
    ("tech/sinking-pads-code.md", "Sinking pads in code", "experimental", "SIMULATED", "2026-12-16",
     ["tech", "levels"],
     "A sinking pad starts a 1.5 s timer when the frog lands. The ripple warning plays at 0.5 s; the pad goes "
     "under at 1.5 s and comes back after 3 s."),
    ("tech/animation-timing.md", "Animation timing", "verified", "PLAYED", "2026-12-16", ["tech", "animation"],
     "UI panels slide in over 0.3 s with an ease-out curve. Measured recordings must start within one frame "
     "of the button press."),
]

QUERIES = [
    {"id": "q01", "query": "how long does a hop last", "relevant": ["design/jump-feel.md"]},
    {"id": "q02", "query": "coyote time input buffer", "relevant": ["design/coyote-time.md"]},
    {"id": "q03", "query": "what happens when the frog falls in the water", "relevant": ["design/no-fail-state.md"]},
    {"id": "q04", "query": "are there random prize boxes", "relevant": ["design/rewards.md",
                                                                       "safety/kid-friendly-rules.md"]},
    {"id": "q05", "query": "can we add background music", "relevant": ["audio/sound-effects-only.md"]},
    {"id": "q06", "query": "minimum touch target size on phones", "relevant": ["ui/button-sizes.md",
                                                                              "controls/phone-controls.md"]},
    {"id": "q07", "query": "colour of collectibles", "relevant": ["art/color-palette.md"]},
    {"id": "q08", "query": "sinking pad timer", "relevant": ["tech/sinking-pads-code.md", "art/lily-pads.md"]},
    {"id": "q09", "query": "who gives tips to the player", "relevant": ["design/friends.md",
                                                                       "levels/tutorial-garden.md"]},
    {"id": "q10", "query": "frames per second target", "relevant": ["testing/performance-budget.md"]},
    {"id": "q11", "query": "hop sound was late", "relevant": ["audio/hop-sound.md"]},
    {"id": "q12", "query": "is there free text chat", "relevant": ["safety/chat-and-friends.md"]},
    {"id": "q13", "query": "when does progress save", "relevant": ["tech/save-data.md"]},
    {"id": "q14", "query": "how do we run playtests with children", "relevant": ["testing/playtest-plan.md"]},
    {"id": "q15", "query": "camera angle", "relevant": ["design/camera.md"]},
    {"id": "q16", "query": "keeping things readable for kids who cannot read yet",
     "relevant": ["ui/text-readability.md"]},
    {"id": "q17", "query": "what makes the game get harder", "relevant": ["design/difficulty-curve.md"]},
    {"id": "q18", "query": "rain particles on old phones", "relevant": ["art/rain-effect.md"]},
    {"id": "q19", "query": "which bugs do we fix first", "relevant": ["testing/bug-triage.md"]},
    {"id": "q20", "query": "panel slide in easing", "relevant": ["tech/animation-timing.md"]},
    # Paraphrases with few shared words: a plain BM25 baseline is expected to struggle here.
    {"id": "q21", "query": "is it ok to sell mystery loot", "relevant": ["design/rewards.md",
                                                                        "safety/kid-friendly-rules.md"]},
    {"id": "q22", "query": "stop players getting dizzy", "relevant": ["design/camera.md"]},
    {"id": "q23", "query": "where is the score shown", "relevant": ["ui/hud.md"]},
    {"id": "q24", "query": "secret collectibles behind foliage", "relevant": ["levels/hidden-raindrops.md"]},
]
CONTROL_QUERY = "q02"  # its words are the note's title: the baseline must rank it first

ENTRY = "START_HERE.md"


def front_matter(title, status, evidence, reviewed, tags, extra=""):
    return (f"---\ntitle: {title}\nstatus: {status}\nevidence: {evidence}\nreviewed: {reviewed}\n"
            f"tags: [{', '.join(tags)}]\n{extra}---\n\n")


def write_kb(root: Path) -> None:
    root.mkdir(parents=True)
    (root / "kb.json").write_text('{"name": "Puddle Hop notes", "entry": "START_HERE.md", "stale_after_days": 90}\n',
                                  encoding="utf-8")
    sections: dict[str, list[tuple[str, str]]] = {}
    for path, title, status, evidence, reviewed, tags, body in NOTES:
        extra = ""
        if status == "outdated":
            extra = "superseded_by: color-palette.md\n"
            body = body.replace("\n\nsuperseded", "")
        if path == STALE_NOTE:
            extra += "review_every_days: 60\n"
        p = root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(front_matter(title, status, evidence, reviewed, tags, extra) + f"# {title}\n\n{body}\n",
                     encoding="utf-8")
        sections.setdefault(path.split("/")[0], []).append((path, title))
    lines = [front_matter("Start here", "production", "NOT_TESTED", TODAY, ["index"]),
             "# Puddle Hop notes\n\nThe team's notes for Puddle Hop, a calm game about a frog in a rainy garden.\n"]
    for sec in sorted(sections):
        lines.append(f"\n## {sec.capitalize()}\n\n")
        for path, title in sections[sec]:
            lines.append(f"- [{title}]({path})\n")
    (root / ENTRY).write_text("".join(lines), encoding="utf-8")
