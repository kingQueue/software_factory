extends CharacterBody2D
signal died
var health: int = 3
var speed := 30.0


func _ready() -> void:
	add_to_group("enemy")
	motion_mode = CharacterBody2D.MOTION_MODE_FLOATING
	var shape := CollisionShape2D.new()
	var circle := CircleShape2D.new()
	circle.radius = 4
	shape.shape = circle
	add_child(shape)


func _physics_process(_delta: float) -> void:
	var player = get_tree().get_first_node_in_group("player")
	if player and player.global_position.distance_to(global_position) < 80:
		velocity = (player.global_position - global_position).normalized() * speed
	else:
		velocity = Vector2.ZERO
	move_and_slide()


func take_damage(amount: int) -> void:
	health -= amount
	if health <= 0:
		died.emit()
		queue_free()


func _draw() -> void:
	draw_rect(Rect2(-3, -4, 6, 8), Color("202020"))
	draw_rect(Rect2(-5, -7, 10, 2), Color.BLACK)
