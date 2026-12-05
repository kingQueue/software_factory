extends Node
var run_seed: int = 0
var rng := RandomNumberGenerator.new()
var gold: int = 0
var quests: Dictionary = {}


func new_run() -> void:
	rng.seed = run_seed if run_seed != 0 else int(Time.get_ticks_usec())
	gold = 0
	quests.clear()


func offer_quest(id: String, title: String) -> void:
	if not quests.has(id):
		quests[id] = {"title": title, "state": "active"}


func complete_quest(id: String) -> void:
	if quests.has(id):
		quests[id]["state"] = "done"
		gold += 10
