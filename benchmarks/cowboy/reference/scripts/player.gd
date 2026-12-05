extends CharacterBody2D
const Bullet = preload("res://scripts/bullet.gd")
var speed := 70.0
var health: int = 5
var inventory: Array[String] = []
var facing := Vector2.RIGHT
var cooldown := 0.0


func _ready() -> void:
	add_to_group("player")
	motion_mode = CharacterBody2D.MOTION_MODE_FLOATING
	var shape := CollisionShape2D.new()
	var circle := CircleShape2D.new()
	circle.radius = 4
	shape.shape = circle
	add_child(shape)


func _physics_process(delta: float) -> void:
	cooldown = max(0.0, cooldown - delta)
	var dir := Input.get_vector("move_left", "move_right", "move_up", "move_down")
	if dir != Vector2.ZERO:
		facing = dir.normalized()
	velocity = dir * speed
	move_and_slide()
	if Input.is_action_pressed("shoot") and cooldown == 0.0:
		shoot(facing)


func shoot(direction: Vector2) -> Node:
	cooldown = 0.25
	var b = Bullet.new()
	b.direction = direction.normalized()
	b.position = position + b.direction * 6
	get_parent().add_child(b)
	return b


func collect(item_name: String) -> void:
	inventory.append(item_name)


func interact() -> String:
	for npc in get_tree().get_nodes_in_group("npc"):
		if npc.global_position.distance_to(global_position) < 24:
			return npc.talk()
	return ""


func take_damage(amount: int) -> void:
	health -= amount


func _draw() -> void:
	draw_rect(Rect2(-3, -4, 6, 8), Color("8b5a2b"))
	draw_rect(Rect2(-5, -7, 10, 2), Color("3b2414"))
