bl_info = {
    "name": "Auto Delete Loose on Import",
    "author": "AI Assistant",
    "version": (1, 7),
    "blender": (3, 0, 0),
    "location": "View3D > Sidebar (N) > Clean Up",
    "description": "Prompts on import to delete loose geometry, selects loose objects, and batch cleans selected meshes",
    "category": "Mesh",
}

import bpy
import bmesh
from bpy.app.handlers import persistent

_existing_meshes = set()
_pending_mesh_names = []


def ensure_object_mode(context):
    if context.active_object and context.active_object.mode != 'OBJECT':
        bpy.ops.object.mode_set(mode='OBJECT')
    elif context.mode != 'OBJECT' and bpy.ops.object.mode_set.poll():
        bpy.ops.object.mode_set(mode='OBJECT')


def count_loose(mesh):
    bm = bmesh.new()
    bm.from_mesh(mesh)
    v = sum(1 for x in bm.verts if not x.link_edges)
    e = sum(1 for x in bm.edges if not x.link_faces)
    f = sum(1 for x in bm.faces if all(len(ed.link_faces) <= 1 for ed in x.edges))
    bm.free()
    return v, e, f


def clean_mesh(mesh, use_v=True, use_e=True, use_f=False):
    bm = bmesh.new()
    bm.from_mesh(mesh)
    start = len(bm.verts) + len(bm.edges) + len(bm.faces)

    if use_f:
        bmesh.ops.delete(bm, geom=[x for x in bm.faces if all(len(ed.link_faces) <= 1 for ed in x.edges)], context='FACES')
    if use_e:
        bmesh.ops.delete(bm, geom=[x for x in bm.edges if not x.link_faces], context='EDGES')
    if use_v:
        bmesh.ops.delete(bm, geom=[x for x in bm.verts if not x.link_edges], context='VERTS')

    removed = start - (len(bm.verts) + len(bm.edges) + len(bm.faces))
    if removed > 0:
        bm.to_mesh(mesh)
        mesh.update()
    bm.free()
    return removed


class MESH_OT_confirm_import_cleanup(bpy.types.Operator):
    bl_idname = "mesh.confirm_import_cleanup"
    bl_label = "Clean Loose Geometry on Import?"
    bl_options = {'REGISTER', 'UNDO'}

    v_cnt: bpy.props.IntProperty(default=0)
    e_cnt: bpy.props.IntProperty(default=0)
    f_cnt: bpy.props.IntProperty(default=0)
    m_cnt: bpy.props.IntProperty(default=0)

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=380)

    def draw(self, context):
        sc = context.scene
        col = self.layout
        col.label(text=f"Found {self.v_cnt} vert(s), {self.e_cnt} edge(s), {self.f_cnt} face(s)", icon='ERROR')
        col.label(text=f"across {self.m_cnt} newly imported mesh(es).")
        col.separator()
        row = col.row(align=True)
        row.prop(sc, "clean_loose_verts", text="Vertices")
        row.prop(sc, "clean_loose_edges", text="Edges")
        row.prop(sc, "clean_loose_faces", text="Faces")

    def execute(self, context):
        global _pending_mesh_names
        ensure_object_mode(context)
        sc = context.scene
        cleaned, total = 0, 0
        for name in _pending_mesh_names:
            mesh = bpy.data.meshes.get(name)
            if mesh and mesh.users > 0:
                rem = clean_mesh(mesh, sc.clean_loose_verts, sc.clean_loose_edges, sc.clean_loose_faces)
                if rem > 0:
                    cleaned += 1
                    total += rem
        _pending_mesh_names.clear()
        ensure_object_mode(context)
        self.report({'INFO'}, f"Cleaned {cleaned} mesh(es), removed {total} loose element(s).")
        return {'FINISHED'}

    def cancel(self, context):
        _pending_mesh_names.clear()


def _deferred_import_check():
    global _existing_meshes, _pending_mesh_names
    sc = bpy.context.scene
    if not getattr(sc, "prompt_delete_loose_on_import", True):
        _existing_meshes.clear()
        return None

    new_meshes = [m for m in bpy.data.meshes if m not in _existing_meshes and m.users > 0]
    _existing_meshes.clear()

    tv, te, tf, dirty = 0, 0, 0, []
    for m in new_meshes:
        vc, ec, fc = count_loose(m)
        if vc or ec or fc:
            tv += vc
            te += ec
            tf += fc
            dirty.append(m.name)

    if dirty:
        _pending_mesh_names = dirty
        bpy.ops.mesh.confirm_import_cleanup('INVOKE_DEFAULT', v_cnt=tv, e_cnt=te, f_cnt=tf, m_cnt=len(dirty))
    return None


@persistent
def _on_depsgraph_update(scene, depsgraph):
    if not getattr(scene, "prompt_delete_loose_on_import", True):
        return
    wm = bpy.context.window_manager
    if wm and wm.operators:
        op_id = getattr(wm.operators[-1], "bl_idname", "")
        if "IMPORT" in op_id or op_id.endswith("_IMPORT"):
            if not bpy.app.timers.is_registered(_deferred_import_check):
                _existing_meshes.clear()
                _existing_meshes.update(bpy.data.meshes)
                bpy.app.timers.register(_deferred_import_check, first_interval=0.05)


class MESH_OT_select_loose_objects(bpy.types.Operator):
    bl_idname = "mesh.select_loose_objects"
    bl_label = "Select Loose Objects"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        ensure_object_mode(context)
        sc = context.scene
        uv, ue, uf = sc.clean_loose_verts, sc.clean_loose_edges, sc.clean_loose_faces
        if not (uv or ue or uf):
            self.report({'WARNING'}, "Enable Vertices, Edges, or Faces first.")
            return {'CANCELLED'}

        cache, matched = {}, []
        for obj in context.view_layer.objects:
            if obj.type == 'MESH' and obj.visible_get():
                m = obj.data
                if m not in cache:
                    vc, ec, fc = count_loose(m)
                    cache[m] = (uv and vc > 0) or (ue and ec > 0) or (uf and fc > 0)
                if cache[m]:
                    matched.append(obj)

        bpy.ops.object.select_all(action='DESELECT')
        for obj in matched:
            obj.select_set(True)
        if matched:
            context.view_layer.objects.active = matched[0]
        ensure_object_mode(context)
        self.report({'INFO'}, f"Selected {len(matched)} object(s) with loose geometry.")
        return {'FINISHED'}


class MESH_OT_batch_delete_loose(bpy.types.Operator):
    bl_idname = "mesh.batch_delete_loose"
    bl_label = "Delete Loose (Selected)"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return any(obj.type == 'MESH' for obj in context.selected_objects)

    def execute(self, context):
        ensure_object_mode(context)
        sc = context.scene
        cleaned, total, done = 0, 0, set()
        for obj in context.selected_objects:
            if obj.type == 'MESH' and obj.data not in done:
                done.add(obj.data)
                rem = clean_mesh(obj.data, sc.clean_loose_verts, sc.clean_loose_edges, sc.clean_loose_faces)
                if rem > 0:
                    cleaned += 1
                    total += rem
        ensure_object_mode(context)
        self.report({'INFO'}, f"Cleaned {cleaned} mesh(es), removed {total} loose element(s).")
        return {'FINISHED'}


class VIEW3D_PT_batch_delete_loose(bpy.types.Panel):
    bl_label = "Mesh Clean Up"
    bl_idname = "VIEW3D_PT_batch_delete_loose"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Clean Up"

    def draw(self, context):
        sc = context.scene
        layout = self.layout
        layout.prop(sc, "prompt_delete_loose_on_import", text="Ask on Import")
        layout.separator()
        row = layout.row(align=True)
        row.prop(sc, "clean_loose_verts", text="Vertices")
        row.prop(sc, "clean_loose_edges", text="Edges")
        row.prop(sc, "clean_loose_faces", text="Faces")
        layout.separator()
        col = layout.column(align=True)
        col.scale_y = 1.25
        col.operator("mesh.select_loose_objects", icon='RESTRICT_SELECT_OFF')
        col.separator(factor=0.5)
        col.operator("mesh.batch_delete_loose", icon='TRASH')


classes = (
    MESH_OT_confirm_import_cleanup,
    MESH_OT_select_loose_objects,
    MESH_OT_batch_delete_loose,
    VIEW3D_PT_batch_delete_loose,
)


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.prompt_delete_loose_on_import = bpy.props.BoolProperty(name="Ask on Import", default=True)
    bpy.types.Scene.clean_loose_verts = bpy.props.BoolProperty(name="Vertices", default=True)
    bpy.types.Scene.clean_loose_edges = bpy.props.BoolProperty(name="Edges", default=True)
    bpy.types.Scene.clean_loose_faces = bpy.props.BoolProperty(name="Faces", default=False)
    if _on_depsgraph_update not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_on_depsgraph_update)


def unregister():
    if _on_depsgraph_update in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_depsgraph_update)
    if bpy.app.timers.is_registered(_deferred_import_check):
        bpy.app.timers.unregister(_deferred_import_check)
    del bpy.types.Scene.prompt_delete_loose_on_import
    del bpy.types.Scene.clean_loose_verts
    del bpy.types.Scene.clean_loose_edges
    del bpy.types.Scene.clean_loose_faces
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
