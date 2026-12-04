bl_info = {
    "name": "Sync Transform Dot Keys to All Selected",
    "author": "AI Assistant",
    "version": (1, 3),
    "blender": (5, 0, 0),
    "location": "View3D > Sidebar (N) > Key Selected",
    "description": "Uses Blender's Message Bus to mirror Transform animate-dot clicks to all selected objects",
    "category": "Animation",
}

import bpy
from bpy.app.handlers import persistent

VALID_PROPS = (
    "location",
    "rotation_euler",
    "rotation_quaternion",
    "rotation_axis_angle",
    "scale",
)

_msgbus_owner = object()
_prev_key_snapshot = {}
_is_syncing = False


def _get_fcurves(obj):
    anim_data = getattr(obj, "animation_data", None)
    if not anim_data or not anim_data.action:
        return None
    action = anim_data.action
    if hasattr(action, "fcurves"):
        return action.fcurves
    try:
        from bpy_extras import anim_utils
        slot = getattr(anim_data, "action_slot", None)
        if slot:
            cbag = anim_utils.action_get_channelbag_for_slot(action, slot)
            if cbag:
                return cbag.fcurves
    except Exception:
        pass
    return None


def _get_key_state(obj, frame):
    """Returns a dict of {(prop_name, array_index): bool} for the object at the given frame."""
    state = {}
    fcurves = _get_fcurves(obj)
    for prop in VALID_PROPS:
        arr_len = len(getattr(obj, prop))
        for idx in range(arr_len):
            state[(prop, idx)] = False

    if fcurves:
        for fc in fcurves:
            if fc.data_path in VALID_PROPS:
                has_kp = any(abs(kp.co.x - frame) < 0.01 for kp in fc.keyframe_points)
                state[(fc.data_path, fc.array_index)] = has_kp
    return state


def _refresh_snapshot():
    global _prev_key_snapshot
    ctx = bpy.context
    active = getattr(ctx, "active_object", None)
    scene = getattr(ctx, "scene", None)
    if active and scene:
        _prev_key_snapshot = _get_key_state(active, scene.frame_current)
    else:
        _prev_key_snapshot = {}


def _on_action_or_slot_changed():
    """Fires via msgbus whenever an animate dot adds/removes a keyframe on the active object."""
    global _prev_key_snapshot, _is_syncing
    if _is_syncing:
        return

    ctx = bpy.context
    scene = getattr(ctx, "scene", None)
    active = getattr(ctx, "active_object", None)
    sel = getattr(ctx, "selected_objects", [])

    if not scene or not active or len(sel) <= 1:
        _refresh_snapshot()
        return

    if not getattr(scene, "sync_dot_keys_enabled", True):
        _refresh_snapshot()
        return

    frame = scene.frame_current
    current_state = _get_key_state(active, frame)

    # Compare against previous keyframe state on this frame
    added = []
    removed = []
    for key, now_has in current_state.items():
        had_before = _prev_key_snapshot.get(key, False)
        if now_has and not had_before:
            added.append(key)
        elif not now_has and had_before:
            removed.append(key)

    if added or removed:
        _is_syncing = True
        try:
            for obj in sel:
                if obj == active:
                    continue
                for prop, idx in added:
                    if hasattr(obj, prop):
                        obj.keyframe_insert(data_path=prop, index=idx, frame=frame)
                for prop, idx in removed:
                    if hasattr(obj, prop):
                        try:
                            obj.keyframe_delete(data_path=prop, index=idx, frame=frame)
                        except RuntimeError:
                            pass
        finally:
            _is_syncing = False

    _prev_key_snapshot = current_state


def _register_msgbus():
    bpy.msgbus.clear_by_owner(_msgbus_owner)
    # Subscribe to changes on AnimData.action and AnimData.action_slot across all objects
    bpy.msgbus.subscribe_rna(
        key=(bpy.types.AnimData, "action"),
        owner=_msgbus_owner,
        args=(),
        notify=_on_action_or_slot_changed,
    )
    if hasattr(bpy.types.AnimData, "action_slot"):
        bpy.msgbus.subscribe_rna(
            key=(bpy.types.AnimData, "action_slot"),
            owner=_msgbus_owner,
            args=(),
            notify=_on_action_or_slot_changed,
        )


@persistent
def _on_depsgraph_or_frame_update(scene, depsgraph=None):
    """Keeps the baseline keyframe snapshot updated when scrubbing frames or selecting objects."""
    if _is_syncing:
        return
    # Also catch keyframe edits on already-existing Actions where action/slot pointer didn't change
    active = getattr(bpy.context, "active_object", None)
    sel = getattr(bpy.context, "selected_objects", [])
    if active and len(sel) > 1 and getattr(scene, "sync_dot_keys_enabled", True):
        if depsgraph and depsgraph.id_type_updated('ACTION'):
            _on_action_or_slot_changed()
            return
    _refresh_snapshot()


@persistent
def _on_load_post(dummy):
    _register_msgbus()
    _refresh_snapshot()


class VIEW3D_PT_sync_dot_keys(bpy.types.Panel):
    bl_label = "Key Selected Dots"
    bl_idname = "VIEW3D_PT_sync_dot_keys"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Key Selected"

    def draw(self, context):
        layout = self.layout
        layout.prop(context.scene, "sync_dot_keys_enabled", text="Sync Animate Dots to Selected")
        layout.label(text="Click any Transform dot to key all selected.", icon='INFO')


def register():
    bpy.utils.register_class(VIEW3D_PT_sync_dot_keys)
    bpy.types.Scene.sync_dot_keys_enabled = bpy.props.BoolProperty(
        name="Sync Animate Dots to Selected",
        description="Mirror Transform animate-dot clicks on the active object to all selected objects",
        default=True,
    )

    _register_msgbus()
    _refresh_snapshot()

    if _on_depsgraph_or_frame_update not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_on_depsgraph_or_frame_update)
    if _on_depsgraph_or_frame_update not in bpy.app.handlers.frame_change_post:
        bpy.app.handlers.frame_change_post.append(_on_depsgraph_or_frame_update)
    if _on_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(_on_load_post)


def unregister():
    bpy.msgbus.clear_by_owner(_msgbus_owner)
    if _on_depsgraph_or_frame_update in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_depsgraph_or_frame_update)
    if _on_depsgraph_or_frame_update in bpy.app.handlers.frame_change_post:
        bpy.app.handlers.frame_change_post.remove(_on_depsgraph_or_frame_update)
    if _on_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load_post)

    del bpy.types.Scene.sync_dot_keys_enabled
    bpy.utils.unregister_class(VIEW3D_PT_sync_dot_keys)


if __name__ == "__main__":
    register()
