extends SceneTree
## Compiles every project script with autoloads available (--check-only lacks them).


func scan(dir: String, out: Array) -> void:
	for name in DirAccess.get_directories_at(dir):
		if not name.begins_with(".") and name != "tests":
			scan(dir.path_join(name), out)
	for name in DirAccess.get_files_at(dir):
		if name.ends_with(".gd") and not name.begins_with("_factory_"):
			out.append(dir.path_join(name))


func _initialize() -> void:
	var paths := []
	scan("res://", paths)
	var failed := []
	for path in paths:
		var script = load(path)
		if script == null or not script.can_instantiate():
			failed.append(path)
	for path in failed:
		printerr("SCRIPT ERROR: could not compile ", path)
	print("FACTORY_PARSE checked=%d failed=%d" % [paths.size(), failed.size()])
	quit(1 if failed.size() > 0 else 0)
