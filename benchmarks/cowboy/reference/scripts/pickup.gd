extends Area2D
var item_name: String = "coin"


func _ready() -> void:
	add_to_group("pickup")
	var shape := CollisionShape2D.new()
	var circle := CircleShape2D.new()
	circle.radius = 4
	shape.shape = circle
	add_child(shape)
	body_entered.connect(_on_body_entered)


func _on_body_entered(body: Node) -> void:
	if body.is_in_group("player"):
		body.collect(item_name)
		queue_free()


func _draw() -> void:
	draw_rect(Rect2(-2, -2, 4, 4), Color.GOLD)
