GUIDE = (
    "Godot 4.4 GDScript, 2D. The scaffold already provides project.godot (320x180 pixel-art viewport, "
    "nearest filtering, autoloads InputSetup and GameState), scenes/main.tscn whose root runs "
    "scripts/main.gd, input actions move_left/move_right/move_up/move_down/shoot/interact, and stubs "
    "scripts/main.gd and autoload/game_state.gd for tasks to own and replace. Build every node in code "
    "(no new .tscn), draw pixel art procedurally with _draw(), use groups to find nodes. Playable core "
    "loop first, then content, then polish. Tests are headless SceneTree scripts."
)

# Files the scaffold owns; plans may not assign them to a slice.
RESERVED = ("project.godot", "autoload/input_setup.gd", "export_presets.cfg")

INPUT_SETUP = '''extends Node
## Registers the project's input actions at startup (scaffold-owned; do not edit).
const KEYS := {
	"move_left": [KEY_A, KEY_LEFT],
	"move_right": [KEY_D, KEY_RIGHT],
	"move_up": [KEY_W, KEY_UP],
	"move_down": [KEY_S, KEY_DOWN],
	"shoot": [KEY_SPACE, KEY_J],
	"interact": [KEY_E, KEY_ENTER],
}


func _init() -> void:
	for action in KEYS:
		if not InputMap.has_action(action):
			InputMap.add_action(action)
		for key in KEYS[action]:
			var ev := InputEventKey.new()
			ev.physical_keycode = key
			InputMap.action_add_event(action, ev)
	var click := InputEventMouseButton.new()
	click.button_index = MOUSE_BUTTON_LEFT
	InputMap.action_add_event("shoot", click)
'''

GAME_STATE = '''extends Node
## Global run state (autoload "GameState"). Owned by a slice; extend freely but keep these members.
var run_seed: int = 0  # 0 means pick a random seed in new_run()
var rng := RandomNumberGenerator.new()
var gold: int = 0
var quests: Dictionary = {}  # id -> {"title": String, "state": "offered"|"active"|"done"}


func new_run() -> void:
	rng.seed = run_seed if run_seed != 0 else int(Time.get_ticks_usec())
	gold = 0
	quests.clear()
'''


def scaffold(kind):
    return {
        "project.godot": """config_version=5

[application]
config/name="Factory Game"
run/main_scene="res://scenes/main.tscn"

[autoload]
InputSetup="*res://autoload/input_setup.gd"
GameState="*res://autoload/game_state.gd"

[display]
window/size/viewport_width=320
window/size/viewport_height=180
window/size/window_width_override=1280
window/size/window_height_override=720
window/stretch/mode="viewport"

[rendering]
renderer/rendering_method="gl_compatibility"
renderer/rendering_method.mobile="gl_compatibility"
textures/canvas_textures/default_texture_filter=0
""",
        "scenes/main.tscn": """[gd_scene load_steps=2 format=3]

[ext_resource type="Script" path="res://scripts/main.gd" id="1"]

[node name="Main" type="Node2D"]
script = ExtResource("1")
""",
        "scripts/main.gd": "extends Node2D\n## Main entry point (stub). The owning slice builds the game world here in code.\n",
        "autoload/input_setup.gd": INPUT_SETUP,
        "autoload/game_state.gd": GAME_STATE,
        "export_presets.cfg": '[preset.0]\nname="Linux"\nplatform="Linux/X11"\nrunnable=true\nexport_filter="all_resources"\ninclude_filter=""\nexclude_filter=""\nexport_path="build/game.x86_64"\n[preset.0.options]\nbinary_format/architecture="x86_64"\n',
    }


def checks(kind, root, final):
    # Acceptance tests run as their own commands. Parse-checking them here would
    # reject a baseline suite that loads scripts the slice has not written yet.
    # --check-only cannot see autoloads, so compile scripts inside the engine instead.
    return (
        [["godot", "--headless", "--import"], ["godot", "--headless", "--script", "_factory_parse.gd"]]
        + [["godot", "--headless", "--fixed-fps", "60", "--quit-after", "600" if final else "180"]]
    )
