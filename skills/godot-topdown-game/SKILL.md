---
name: godot-topdown-game
description: Architecture and member contract for 2D top-down action, roguelike, shooter or RPG games with player, enemies, items, NPC dialogue and quests
playbooks: godot
roles: architect, implementer, qa
---
Build the world in code from scripts/main.gd (root of scenes/main.tscn). One script per entity under scripts/. Keep these names and members so slices fit together:
- scripts/player.gd extends CharacterBody2D, group "player": `var health: int`, `var inventory: Array[String]`, `func collect(item_name: String)`, `func shoot(direction: Vector2) -> Node` (spawns a projectile into get_parent(), returns it), `func interact() -> String` (talk() of the nearest "npc" within 24 px, else ""), `func take_damage(amount: int)`. Moves with Input.get_vector; holding "shoot" fires toward the facing direction with a cooldown.
- scripts/bullet.gd extends Area2D, group "projectile": `var direction: Vector2`, moves each physics frame, on body_entered calls `body.take_damage(1)` for group "enemy", frees itself on hit or after ~1.5 s.
- scripts/enemy.gd extends CharacterBody2D, group "enemy": `var health: int`, `func take_damage(amount: int)` (queue_free when health <= 0, emit `died`), chases the player when near; touching hurts the player.
- scripts/pickup.gd extends Area2D, group "pickup": `var item_name: String`; on body_entered by "player": `body.collect(item_name)` then queue_free().
- scripts/npc.gd extends StaticBody2D, group "npc": `var npc_name: String`, `var lines: Array[String]`, `var quest_id: String`, `func talk() -> String` returns the next line; a quest giver calls GameState to offer or complete its quest.
- autoload/game_state.gd (autoload GameState): keep `run_seed`, `rng`, `gold`, `quests` (id -> {"title", "state": "offered"|"active"|"done"}); add `offer_quest(id, title)`, `complete_quest(id)`.
- scripts/main.gd: `GameState.new_run()` first, then place buildings (StaticBody2D rects), 3+ NPCs, enemies and pickups at positions from `GameState.rng` (roguelike: layout changes with run_seed), add the player with a Camera2D child, and a CanvasLayer HUD Label for health, items, gold, dialogue and quest log. Show `player.interact()` text when "interact" is pressed. Restart the run when the player dies.
Suggested slice order: game_state + player + bullet; enemy; pickup; npc + quests; main (town assembly + HUD); README. Each slice owns only its listed files; a later slice preloads earlier scripts by path.
Pixel style: 320x180 viewport; characters ~6x8 px drawn with draw_rect; earthy western palette (sand c2a36b, wood 8b5a2b, dark 3b2414).
