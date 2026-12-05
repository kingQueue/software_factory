extends Area2D
var direction := Vector2.RIGHT
var speed := 180.0
var life := 1.5


func _ready() -> void:
	add_to_group("projectile")
	var shape := CollisionShape2D.new()
	var circle := CircleShape2D.new()
	circle.radius = 2
	shape.shape = circle
	add_child(shape)
	body_entered.connect(_on_body_entered)


func _physics_process(delta: float) -> void:
	position += direction * speed * delta
	life -= delta
	if life <= 0:
		queue_free()


func _on_body_entered(body: Node) -> void:
	if body.is_in_group("enemy"):
		body.take_damage(1)
		queue_free()
	elif not body.is_in_group("player"):
		queue_free()


func _draw() -> void:
	draw_rect(Rect2(-1, -1, 2, 2), Color.YELLOW)
