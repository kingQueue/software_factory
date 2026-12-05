extends StaticBody2D
var npc_name: String = "Townsfolk"
var lines: Array[String] = ["Howdy, stranger."]
var quest_id: String = ""
var talks: int = 0


func _ready() -> void:
	add_to_group("npc")
	var shape := CollisionShape2D.new()
	var rect := RectangleShape2D.new()
	rect.size = Vector2(8, 8)
	shape.shape = rect
	add_child(shape)


func talk() -> String:
	talks += 1
	if quest_id != "":
		GameState.offer_quest(quest_id, "Clear out the outlaws")
	return npc_name + ": " + lines[(talks - 1) % lines.size()]


func _draw() -> void:
	draw_rect(Rect2(-3, -4, 6, 8), Color("4060c0"))
