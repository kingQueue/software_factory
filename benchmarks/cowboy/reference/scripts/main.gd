extends Node2D
const Player = preload("res://scripts/player.gd")
const Enemy = preload("res://scripts/enemy.gd")
const Pickup = preload("res://scripts/pickup.gd")
const Npc = preload("res://scripts/npc.gd")
var player
var label: Label


func _ready() -> void:
	GameState.new_run()
	var rng: RandomNumberGenerator = GameState.rng
	player = Player.new()
	player.position = Vector2(160, 90)
	add_child(player)
	var cam := Camera2D.new()
	player.add_child(cam)
	for i in 3:
		var n = Npc.new()
		n.npc_name = ["Sheriff", "Barkeep", "Smith"][i]
		n.quest_id = "outlaws" if i == 0 else ""
		n.position = Vector2(60 + i * 100, 40)
		add_child(n)
	for i in 4:
		var e = Enemy.new()
		e.position = Vector2(rng.randf_range(20, 300), rng.randf_range(120, 170))
		add_child(e)
	for i in 5:
		var p = Pickup.new()
		p.item_name = ["coin", "badge", "bullets"][i % 3]
		p.position = Vector2(rng.randf_range(20, 300), rng.randf_range(60, 110))
		add_child(p)
	var ui := CanvasLayer.new()
	label = Label.new()
	ui.add_child(label)
	add_child(ui)


func _process(_delta: float) -> void:
	if Input.is_action_just_pressed("interact"):
		label.text = player.interact()
	if get_tree().get_nodes_in_group("enemy").is_empty() and GameState.quests.has("outlaws"):
		GameState.complete_quest("outlaws")


func _draw() -> void:
	draw_rect(Rect2(0, 0, 320, 180), Color("c2a36b"))
