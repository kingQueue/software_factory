GUIDE = "Godot 4.x GDScript. Start from project.godot and scenes/main.tscn. Implement playable core loop then content and polish. Use scripts/, autoload/, original procedural assets and headless SceneTree tests that return nonzero on failure."


def scaffold(kind):
    return {
        "project.godot": 'config_version=5\n[application]\nconfig/name="Factory Game"\nrun/main_scene="res://scenes/main.tscn"\n[rendering]\nrenderer/rendering_method="gl_compatibility"\n',
        "scenes/main.tscn": '[gd_scene format=3]\n[node name="Main" type="Node2D"]\n',
        "autoload/README.md": "Place project autoload scripts here.\n",
        "scripts/README.md": "Gameplay scripts.\n",
        "export_presets.cfg": '[preset.0]\nname="Linux"\nplatform="Linux/X11"\nrunnable=true\nexport_filter="all_resources"\ninclude_filter=""\nexclude_filter=""\nexport_path="build/game.x86_64"\n[preset.0.options]\nbinary_format/architecture="x86_64"\n',
    }


def checks(kind, root, final):
    return (
        [["godot", "--headless", "--import"]]
        + [
            [
                "godot",
                "--headless",
                "--check-only",
                "--script",
                f.relative_to(root).as_posix(),
            ]
            for f in sorted(root.rglob("*.gd"))
        ]
        + [["godot", "--headless", "--fixed-fps", "60", "--quit-after", "180"]]
    )
