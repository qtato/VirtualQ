"""Unreal Engine 5.8 Editor Python Setup Script for VirtualQ.
Run inside UE 5.8 via: Tools -> Execute Python Script
"""

import unreal


def setup_openvp_camera():
    editor_actor_sub = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    cam = editor_actor_sub.spawn_actor_from_class(
        unreal.CineCameraActor, unreal.Vector(0.0, 0.0, 150.0), unreal.Rotator(0.0, 0.0, 0.0)
    )
    cam.set_actor_label("VirtualQ_CineCamera")

    filmback = cam.get_cine_camera_component().filmback
    filmback.sensor_width = 35.9
    filmback.sensor_height = 24.0
    cam.get_cine_camera_component().filmback = filmback

    unreal.log("VirtualQ: Spawned VirtualQ_CineCamera (35.9x24.0mm Full Frame).")
    unreal.log("Next: Window -> Virtual Production -> Live Link -> + Source -> OpenTrackIO (UDP 55555) or FreeD (UDP 40000).")


if __name__ == "__main__":
    setup_openvp_camera()
