---
name: godot-testing
description: Write headless Godot SceneTree acceptance tests in GDScript that exit nonzero on failure
playbooks: godot
roles: qa, implementer
---
A test is `tests/sN/test_<name>.gd` run as `["godot", "--headless", "--script", "tests/sN/test_<name>.gd"]`.
Rules:
- Use `load("res://scripts/x.gd")` (never preload) so a missing script fails at runtime, not at parse time.
- Autoloads (GameState) exist in tests: `root.get_node("GameState")`.
- Add nodes to `root` so _ready() runs. Step physics with `await physics_frame`.
- Any SCRIPT ERROR or ERROR line fails the run, so check for null before calling.
- Exit with quit(1) on any failure, quit(0) on success. Print the reason with printerr.
Template:
```
extends SceneTree
var failures := []


func expect(ok, msg: String) -> void:
	if not ok:
		failures.append(msg)


func _initialize() -> void:
	_run()


func _run() -> void:
	var Player = load("res://scripts/player.gd")
	if Player == null:
		printerr("FAIL: scripts/player.gd missing")
		quit(1)
		return
	var p = Player.new()
	root.add_child(p)
	await physics_frame
	expect(p.is_in_group("player"), "player joins group player")
	Input.action_press("move_right")
	for i in 10:
		await physics_frame
	Input.action_release("move_right")
	expect(p.position.x > 0, "player moves right")
	for m in failures:
		printerr("FAIL: ", m)
	quit(1 if failures.size() > 0 else 0)
```
To test the whole game: `var main = load("res://scenes/main.tscn").instantiate(); root.add_child(main)`, wait a few physics frames, then query `get_nodes_in_group("enemy")` etc. (SceneTree method).
Test observable behavior from the slice criteria only: groups, properties, method results, node counts, positions. Do not assert exact pixel colors or text wording.
