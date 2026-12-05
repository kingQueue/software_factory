extends SceneTree
## Independent benchmark probe for the cowboy roguelike. It is copied into the
## generated project only at scoring time; factory agents never see it.
## Prints one line: FACTORY_PROBE {json of check -> {ok, detail}}.

var results := {}
var main


func check(name: String, ok, detail = "") -> void:
	results[name] = {"ok": bool(ok), "detail": str(detail)}


func _initialize() -> void:
	_run()


func frames(n: int) -> void:
	for i in n:
		await physics_frame


func group(name: String) -> Array:
	return get_nodes_in_group(name).filter(func(n): return is_instance_valid(n) and not n.is_queued_for_deletion())


func layout() -> Array:
	var out := []
	for g in ["enemy", "pickup", "npc"]:
		for n in group(g):
			out.append(Vector2i(n.global_position))
	out.sort()
	return out


func spawn(seed_value: int) -> void:
	var gs = root.get_node_or_null("GameState")
	if gs and "run_seed" in gs:
		gs.run_seed = seed_value
	var path = ProjectSettings.get_setting("application/run/main_scene", "")
	var scene = load(path) if path != "" else null
	main = scene.instantiate() if scene else null
	if main:
		root.add_child(main)
		current_scene = main
	await frames(5)


func finish() -> void:
	print("FACTORY_PROBE " + JSON.stringify(results))
	quit(0)


func _run() -> void:
	var gs = root.get_node_or_null("GameState")
	check("game_state_autoload", gs != null)
	await spawn(11)
	check("main_scene_loads", main != null)
	if main == null:
		finish()
		return
	var players := group("player")
	check("one_player", players.size() == 1, players.size())
	check("town_has_npcs", group("npc").size() >= 2, group("npc").size())
	check("enemies_spawn", group("enemy").size() >= 2, group("enemy").size())
	check("items_spawn", group("pickup").size() >= 2, group("pickup").size())
	if players.size() != 1:
		finish()
		return
	var player = players[0]

	# Movement through real input actions.
	var moved := false
	for action in ["move_right", "move_left", "move_down", "move_up"]:
		var start: Vector2 = player.global_position
		Input.action_press(action)
		await frames(15)
		Input.action_release(action)
		if player.global_position.distance_to(start) > 4:
			moved = true
			break
	check("player_moves_with_input", moved)

	# Shooting spawns projectiles (method or the shoot action).
	var before := group("projectile").size()
	var fired := false
	if player.has_method("shoot"):
		player.shoot(Vector2.RIGHT)
	else:
		Input.action_press("shoot")
	for i in 10:
		await physics_frame
		if group("projectile").size() > before:
			fired = true
			break
	Input.action_release("shoot")
	check("shooting_spawns_projectiles", fired, "projectile group")

	# Enemies take damage and die.
	var enemies := group("enemy")
	if enemies.size() > 0 and enemies[0].has_method("take_damage"):
		var e = enemies[0]
		var hp = e.get("health")
		e.take_damage(1)
		check("enemy_takes_damage", hp == null or e.get("health") < hp, str(hp))
		e.take_damage(9999)
		await frames(3)
		check("enemy_dies", not is_instance_valid(e) or e.is_queued_for_deletion())
	else:
		check("enemy_takes_damage", false, "no take_damage(amount)")
		check("enemy_dies", false)

	# A projectile fired at an enemy hurts it.
	enemies = group("enemy")
	if enemies.size() > 0 and player.has_method("shoot"):
		var target = enemies[0]
		var hp0 = target.get("health")
		var hit := false
		for attempt in 6:
			if not is_instance_valid(target) or target.is_queued_for_deletion():
				hit = true
				break
			target.global_position = player.global_position + Vector2(30, 0)
			player.shoot(Vector2.RIGHT)
			await frames(12)
			if not is_instance_valid(target) or target.is_queued_for_deletion() or (hp0 != null and target.get("health") < hp0):
				hit = true
				break
		check("bullets_hit_enemies", hit)
	else:
		check("bullets_hit_enemies", false, "needs enemies and player.shoot(direction)")

	# Walking onto an item collects it.
	var items := group("pickup")
	if items.size() > 0:
		var item = items[0]
		var inv = player.get("inventory")
		var count_before = inv.size() if inv != null else 0
		var gold_before = gs.get("gold") if gs else null
		player.global_position = item.global_position
		await frames(8)
		inv = player.get("inventory")
		var gained = (inv != null and inv.size() > count_before) or (gs and gs.get("gold") != gold_before)
		check("items_collectable", (not is_instance_valid(item) or item.is_queued_for_deletion()) and gained)
	else:
		check("items_collectable", false)

	# Chatting with townsfolk.
	var said := []
	for npc in group("npc"):
		for k in 2:
			player.global_position = npc.global_position + Vector2(0, 10)
			await frames(2)
			var line = player.interact() if player.has_method("interact") else (npc.talk() if npc.has_method("talk") else "")
			if typeof(line) == TYPE_ARRAY:
				line = " ".join(line)
			if str(line).strip_edges() != "":
				said.append(str(line))
	check("npcs_chat", said.size() > 0, said.slice(0, 2))

	# Quests are offered through GameState.
	var quests = gs.get("quests") if gs else null
	var ok_quests = typeof(quests) == TYPE_DICTIONARY and quests.size() > 0
	if ok_quests:
		for q in quests.values():
			ok_quests = ok_quests and typeof(q) == TYPE_DICTIONARY and q.has("state")
	check("quests_offered", ok_quests, quests)

	# Procedural layout differs between seeds (roguelike runs).
	var first := layout()
	main.queue_free()
	await frames(2)
	await spawn(22)
	check("procedural_layout", main != null and layout() != first and layout().size() > 0)
	finish()
