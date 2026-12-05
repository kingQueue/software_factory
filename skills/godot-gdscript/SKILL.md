---
name: godot-gdscript
description: Godot 4 GDScript syntax rules and common errors to avoid in game scripts
playbooks: godot
roles: implementer, asset, reviewer, architect
---
Godot 4.4 only. Godot 3 names are errors:
- KinematicBody2D->CharacterBody2D; instance()->instantiate(); yield->await; update()->queue_redraw()
- export var->@export var; onready var->@onready var; tool->@tool; rand_range->randf_range
- connect("sig", self, "m")->sig.connect(m); emit_signal("s")->s.emit(); empty()->is_empty()
- OS.get_ticks_msec()->Time.get_ticks_msec(); deg2rad->deg_to_rad; PoolStringArray->PackedStringArray
CharacterBody2D: set `velocity` then call `move_and_slide()` with NO arguments. Top-down: `motion_mode = CharacterBody2D.MOTION_MODE_FLOATING` in _ready().
`:=` needs a known type. `var x := dict["k"]` or `:= node.get("p")` is a compile error; write `var x = dict["k"]` or `var x: int = dict["k"]`.
Every function body needs at least one statement (`pass`). Indent with tabs consistently.
Collision: add a CollisionShape2D child in code:
```
var shape := CollisionShape2D.new()
var circle := CircleShape2D.new()
circle.radius = 4
shape.shape = circle
add_child(shape)
```
Area2D detects bodies with `body_entered.connect(_on_body_entered)`.
Load other scripts with `const Enemy = preload("res://scripts/enemy.gd")` then `Enemy.new()`. Avoid class_name; use paths.
Find nodes with `get_tree().get_first_node_in_group("player")` or `get_tree().get_nodes_in_group("enemy")`, never fragile get_node("../X") paths.
Free nodes with queue_free(). Check `is_instance_valid(n)` before using stored references.
Pixel art: override `_draw()` and use `draw_rect(Rect2(x, y, w, h), Color("8b5a2b"))`; call queue_redraw() after visual state changes. No image or audio files.
Autoloads in this project: GameState (run_seed, rng, gold, quests) and InputSetup. Input actions: move_left, move_right, move_up, move_down, shoot, interact. Read movement with `Input.get_vector("move_left", "move_right", "move_up", "move_down")`.
