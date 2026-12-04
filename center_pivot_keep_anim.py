bl_info = {
    "name": "Center Pivot Keep Animation",
    "author": "AI Assistant",
    "version": (1, 3),
    "blender": (3, 0, 0),
    "location": "View3D > Sidebar (N) > Center Pivot w Ani",
    "description": "Centers the origin (Bounding Box or Center of Mass) on selected mesh objects and compensates all location keyframes in Blender 3.x-5.x+",
    "category": "Object",
}

import bpy
from mathutils import Vector, Matrix

try:
    from bpy_extras import anim_utils
except ImportError:
    anim_utils = None


def ensure_object_mode(context):
    if context.active_object and context.active_object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    elif context.mode != 'OBJECT' and bpy.ops.object.mode_set.poll():
        bpy.ops.object.mode_set(mode='OBJECT')


def get_action_fcurves(anim_data, create=False):
    """Returns the fcurves collection for both Blender 5.0+ Slotted Actions and legacy Actions."""
    if not anim_data or not anim_data.action:
        return None
    action = anim_data.action

    # Blender 3.x - 4.4 legacy API
    if hasattr(action, "fcurves"):
        return action.fcurves

    # Blender 4.4+ / 5.0+ Slotted Actions API
    slot = getattr(anim_data, "action_slot", None)
    if anim_utils is not None:
        if create:
            if not slot and getattr(anim_data, "action_suitable_slots", None):
                anim_data.action_slot = anim_data.action_suitable_slots[0]
                slot = anim_data.action_slot
            if not slot and hasattr(action, "slots"):
                slot = action.slots.new(id_type='OBJECT', name="Slot")
                anim_data.action_slot = slot
            if slot and hasattr(anim_utils, "action_ensure_channelbag_for_slot"):
                cbag = anim_utils.action_ensure_channelbag_for_slot(action, slot)
                return cbag.fcurves if cbag else None
        else:
            if slot and hasattr(anim_utils, "action_get_channelbag_for_slot"):
                cbag = anim_utils.action_get_channelbag_for_slot(action, slot)
                return cbag.fcurves if cbag else None

    # Fallback direct traversal for layered actions
    if hasattr(action, "layers"):
        for layer in action.layers:
            for strip in layer.strips:
                if slot and hasattr(strip, "channelbag"):
                    cbag = strip.channelbag(slot, ensure=create)
                    if cbag:
                        return cbag.fcurves
    return None


def get_geometry_center_local(mesh, method='BOUNDS'):
    verts = mesh.vertices
    count = len(verts)
    if count == 0:
        return Vector((0.0, 0.0, 0.0))

    if method == 'CENTER_OF_MASS':
        total = Vector((0.0, 0.0, 0.0))
        for v in verts:
            total += v.co
        return total / count

    min_co = Vector((float('inf'), float('inf'), float('inf')))
    max_co = Vector((float('-inf'), float('-inf'), float('-inf')))
    for v in verts:
        co = v.co
        min_co.x, min_co.y, min_co.z = min(min_co.x, co.x), min(min_co.y, co.y), min(min_co.z, co.z)
        max_co.x, max_co.y, max_co.z = max(max_co.x, co.x), max(max_co.y, co.y), max(max_co.z, co.z)
    return (min_co + max_co) * 0.5


def get_rot_scale_matrix_at_frame(obj, fcurves, frame):
    rot_mode = obj.rotation_mode
    scale = obj.scale.copy()
    rot_euler = obj.rotation_euler.copy()
    rot_quat = obj.rotation_quaternion.copy()
    rot_axis_angle = list(obj.rotation_axis_angle)

    if fcurves:
        for fc in fcurves:
            dp, idx, val = fc.data_path, fc.array_index, fc.evaluate(frame)
            if dp == "scale":
                scale[idx] = val
            elif dp == "rotation_euler":
                rot_euler[idx] = val
            elif dp == "rotation_quaternion":
                rot_quat[idx] = val
            elif dp == "rotation_axis_angle":
                rot_axis_angle[idx] = val

    if rot_mode == 'QUATERNION':
        rot_mat = rot_quat.normalized().to_matrix().to_4x4()
    elif rot_mode == 'AXIS_ANGLE':
        rot_mat = Matrix.Rotation(rot_axis_angle[0], 4, Vector(rot_axis_angle[1:4]))
    else:
        rot_mat = rot_euler.to_matrix().to_4x4()

    return rot_mat @ Matrix.Diagonal((scale.x, scale.y, scale.z, 1.0))


def compensate_animation(obj, local_offset, scene):
    anim_data = obj.animation_data
    fcurves = get_action_fcurves(anim_data, create=False)
    if not fcurves:
        return False

    action = anim_data.action
    loc_fcurves = {fc.array_index: fc for fc in fcurves if fc.data_path == "location"}
    rs_paths = {"rotation_euler", "rotation_quaternion", "rotation_axis_angle", "scale"}
    has_rs_anim = any(fc.data_path in rs_paths for fc in fcurves)

    if not loc_fcurves and not has_rs_anim:
        return False

    if has_rs_anim:
        frame_start = int(round(action.frame_range[0]))
        frame_end = int(round(action.frame_range[1]))
        if frame_end <= frame_start:
            frame_start, frame_end = scene.frame_start, scene.frame_end

        orig_locations = {}
        for f in range(frame_start, frame_end + 1):
            loc = obj.location.copy()
            for axis, fc in loc_fcurves.items():
                loc[axis] = fc.evaluate(f)
            orig_locations[f] = loc

        fcurves = get_action_fcurves(anim_data, create=True)
        for axis in range(3):
            if axis not in loc_fcurves:
                loc_fcurves[axis] = fcurves.new(data_path="location", index=axis)

        for f in range(frame_start, frame_end + 1):
            rs_mat = get_rot_scale_matrix_at_frame(obj, fcurves, f)
            new_loc = orig_locations[f] + (rs_mat.to_3x3() @ local_offset)
            for axis in range(3):
                loc_fcurves[axis].keyframe_points.insert(frame=float(f), value=new_loc[axis], options={'FAST'})

        for fc in loc_fcurves.values():
            fc.update()
        return True

    rs_static = get_rot_scale_matrix_at_frame(obj, None, scene.frame_current).to_3x3()
    static_delta = rs_static @ local_offset
    for axis, fc in loc_fcurves.items():
        delta = static_delta[axis]
        for kp in fc.keyframe_points:
            kp.co.y += delta
            kp.handle_left.y += delta
            kp.handle_right.y += delta
        fc.update()
    return True


class OBJECT_OT_center_pivot_keep_anim(bpy.types.Operator):
    bl_idname = "object.center_pivot_keep_anim"
    bl_label = "Center Pivot (Keep Animation)"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return any(obj.type == 'MESH' for obj in context.selected_objects)

    def execute(self, context):
        ensure_object_mode(context)
        scene = context.scene
        method = getattr(scene, "pivot_center_method", 'BOUNDS')
        selected_meshes = [obj for obj in context.selected_objects if obj.type == 'MESH']

        processed_count = 0
        current_frame = scene.frame_current

        for obj in selected_meshes:
            mesh = obj.data
            if not mesh.vertices:
                continue

            local_offset = get_geometry_center_local(mesh, method=method)
            if local_offset.length < 1e-6:
                continue

            for v in mesh.vertices:
                v.co -= local_offset
            mesh.update()

            for child in obj.children:
                child.matrix_parent_inverse = Matrix.Translation(-local_offset) @ child.matrix_parent_inverse

            compensate_animation(obj, local_offset, scene)

            rs_now = obj.matrix_basis.to_3x3()
            obj.location += rs_now @ local_offset
            processed_count += 1

        scene.frame_set(current_frame)
        ensure_object_mode(context)
        label = "Bounding Box" if method == 'BOUNDS' else "Center of Mass"
        self.report({'INFO'}, f"Centered pivot ({label}) on {processed_count} object(s) with animation preserved.")
        return {'FINISHED'}


class VIEW3D_PT_center_pivot_keep_anim(bpy.types.Panel):
    bl_label = "Center Pivot w Ani"
    bl_idname = "VIEW3D_PT_center_pivot_keep_anim"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Center Pivot w Ani"

    def draw(self, context):
        scene = context.scene
        layout = self.layout
        layout.label(text="Center Method:")
        layout.prop(scene, "pivot_center_method", text="")
        layout.separator()
        col = layout.column(align=True)
        col.scale_y = 1.3
        col.operator("object.center_pivot_keep_anim", icon='PIVOT_BOUNDBOX')


classes = (
    OBJECT_OT_center_pivot_keep_anim,
    VIEW3D_PT_center_pivot_keep_anim,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.pivot_center_method = bpy.props.EnumProperty(
        name="Center Method",
        description="Choose how the new origin (pivot) is calculated",
        items=[
            ('BOUNDS', "Bounding Box Center", "Center the pivot to the middle of the mesh's bounding box"),
            ('CENTER_OF_MASS', "Center of Mass", "Center the pivot to the average position of all vertices"),
        ],
        default='BOUNDS',
    )


def unregister():
    del bpy.types.Scene.pivot_center_method
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
