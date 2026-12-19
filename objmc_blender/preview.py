"""Minecraft hand camera and armor stand previews."""
import math

import bpy
from mathutils import Matrix, Vector

from .mesh import TO_MINECRAFT, is_mesh_source, snapshot, source_layer, source_scene

_view_states = []


def _mesh_sources(layer):
    return sorted((obj for obj in layer.objects if is_mesh_source(obj)), key=lambda obj: obj.name)


def _old_first_person_collection(scene):
    return next((c for c in scene.collection.children if c.get('objmc_first_person')), None)


def first_person_camera(scene):
    camera = scene.get('objmc_first_person_camera')
    if camera is not None and camera.name in scene.objects:
        return camera
    collection = _old_first_person_collection(scene)
    if collection is not None:
        return next((obj for obj in collection.objects if obj.get('objmc_role') == 'camera'), None)
    return None


def _rotation(degrees):
    x, y, z = (math.radians(v) for v in degrees)
    return Matrix.Rotation(x, 4, 'X') @ Matrix.Rotation(y, 4, 'Y') @ Matrix.Rotation(z, 4, 'Z')


def hand_matrix(settings, *, include_scale=True):
    """Minecraft-style camera space: +X right, +Y up, camera looks toward -Z."""
    left = settings.hand == 'LEFT'
    side = -1 if left else 1
    hand = 'left' if left else 'right'
    rotation = list(getattr(settings, hand+'_rotation'))
    translation = list(getattr(settings, hand+'_translation'))
    scale = getattr(settings, hand+'_scale') if include_scale else (1, 1, 1)
    geometry_scale = settings.geometry_scale if include_scale else 1
    # ItemTransform mirrors X translation, Y/Z rotation in the left hand.
    translation[0] *= side
    rotation[1] *= side
    rotation[2] *= side
    if settings.minecraft_target == '26.3':
        # obj-cubed reconstructs the actual vanilla display basis from its
        # carrier. The legacy zx flip and fixed Y turn do not belong here.
        # At zero swing, vanilla attack-transform Y turns cancel each other.
        return (Matrix.Translation((side*0.56, -0.52, -0.72))
                @ Matrix.Translation(Vector(translation)/16)
                @ _rotation(rotation)
                @ Matrix.Diagonal((*scale, 1))
                @ TO_MINECRAFT
                @ Matrix.Scale(geometry_scale, 4))
    return (Matrix.Translation((side*0.56, -0.52, -0.72))
            @ Matrix.Rotation(math.radians(side*45), 4, 'Y')
            @ Matrix.Translation(Vector(translation)/16)
            @ _rotation(rotation)
            @ Matrix.Diagonal((*scale, 1))
            @ Matrix.Diagonal((-1, 1, -1, 1))
            @ TO_MINECRAFT
            @ Matrix.Scale(geometry_scale, 4))


def _position_first_person_camera(camera, settings):
    # A perspective camera can match uniform display scale through its distance.
    # Use the average for independent axis scales and leave the geometry intact.
    scale = settings.left_scale if settings.hand == 'LEFT' else settings.right_scale
    units_per_block = 1 / (settings.geometry_scale * (sum(scale) / 3 or 1))
    transform = hand_matrix(settings, include_scale=False).inverted()
    transform.translation *= units_per_block
    camera.matrix_world = transform
    camera.data.clip_start = 0.01 * units_per_block
    camera.data.clip_end = max(1, 128 * units_per_block)
    camera.data.angle_y = math.radians(settings.fov)


def update_preview(settings, context):
    source = settings.id_data
    camera = source.get('objmc_first_person_camera')
    if camera is not None and camera.name in source.objects:
        _position_first_person_camera(camera, settings)
    for scene in bpy.data.scenes:
        if scene.objmc_source != source:
            continue
        if scene.get('objmc_preview_type') == 'THIRD_PERSON':
            from .third_person import head_matrix
            matrix = head_matrix(settings)
        else:
            matrix = hand_matrix(settings)
        for obj in scene.objects:
            role = obj.get('objmc_role')
            if role == 'item':
                obj.matrix_world = matrix
            elif role == 'camera':
                obj.data.angle_y = math.radians(settings.fov)
    if context.screen:
        for area in context.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def _material(name, color, image=None):
    material = bpy.data.materials.new(name)
    material['objmc_preview'] = True
    material.diffuse_color = color
    material.use_nodes = True
    shader = material.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Base Color'].default_value = color
    shader.inputs['Roughness'].default_value = 0.85
    if image:
        texture = material.node_tree.nodes.new('ShaderNodeTexImage')
        texture.image = image
        texture.interpolation = 'Closest'
        material.node_tree.links.new(texture.outputs['Color'], shader.inputs['Base Color'])
        material.node_tree.links.new(texture.outputs['Alpha'], shader.inputs['Alpha'])
    return material


def _object(collection, name, vertices, faces, material, role):
    mesh = bpy.data.meshes.new(name)
    mesh['objmc_preview'] = True
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    obj['objmc_role'] = role
    obj['objmc_preview_owned'] = True
    collection.objects.link(obj)
    mesh.materials.append(material)
    return obj


def _box(scene, name, material, role):
    vertices = [(x/2, y/2, z/2) for x, y, z in
                [(-1,-1,-1), (1,-1,-1), (1,1,-1), (-1,1,-1),
                 (-1,-1,1), (1,-1,1), (1,1,1), (-1,1,1)]]
    faces = [(0,3,2,1), (4,5,6,7), (0,1,5,4), (1,2,6,5), (2,3,7,6), (3,0,4,7)]
    return _object(scene.collection, name, vertices, faces, material, role)


def _restore_views(scene):
    for entry in list(_view_states):
        owner, area, overlays, shading, camera, view = entry
        if owner == scene:
            try:
                if area.type == 'VIEW_3D':
                    space = area.spaces.active
                    space.overlay.show_overlays = overlays
                    space.shading.type = shading
                    space.use_local_camera, space.camera, space.lock_camera = camera
                    for name, value in view.items():
                        setattr(space.region_3d, name, value)
            except ReferenceError:
                pass
            _view_states.remove(entry)


def _remove_preview_object(obj):
    data = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    if data and data.users == 0:
        if isinstance(data, bpy.types.Mesh):
            bpy.data.meshes.remove(data)
        elif isinstance(data, bpy.types.Camera):
            bpy.data.cameras.remove(data)
        elif isinstance(data, bpy.types.Light):
            bpy.data.lights.remove(data)


def _remove_unused_materials():
    for material in list(bpy.data.materials):
        if material.get('objmc_preview') and material.users == 0:
            bpy.data.materials.remove(material)


def _destroy(scene):
    _restore_views(scene)
    source = scene.objmc_source
    for obj in list(scene.objects):
        if obj.get('objmc_preview_owned'):
            _remove_preview_object(obj)
        # Preserve edits made in the preview, including linked originals.
        elif source and len(obj.users_scene) == 1 and obj.name not in source.objects:
            source.collection.objects.link(obj)
    world = scene.world
    bpy.data.scenes.remove(scene)
    if world and world.users == 0 and world.get('objmc_preview_owned'):
        bpy.data.worlds.remove(world)
    _remove_unused_materials()


def return_windows_to_source(context, scene):
    source = scene.objmc_source
    layer = source.view_layers.get(scene.get('objmc_source_layer', ''))
    for window in context.window_manager.windows:
        if window.scene == scene:
            window.scene = source
            if layer:
                window.view_layer = layer


def _show_camera(context, scene, camera=None):
    areas = [area for area in context.screen.areas if area.type == 'VIEW_3D'] if context.screen else []
    for area in areas:
        space = area.spaces.active
        region = space.region_3d
        _view_states.append((scene, area, space.overlay.show_overlays, space.shading.type,
                             (space.use_local_camera, space.camera, space.lock_camera), {
                                 'view_location': region.view_location.copy(),
                                 'view_rotation': region.view_rotation.copy(),
                                 'view_distance': region.view_distance,
                                 'view_camera_offset': tuple(region.view_camera_offset),
                                 'view_camera_zoom': region.view_camera_zoom,
                                 'view_perspective': region.view_perspective,
                             }))
    if camera is None and context.window:
        context.window.scene = scene
    for area in areas:
        space = area.spaces.active
        if camera is not None:
            if space.local_view:
                camera.local_view_set(space, True)
            space.use_local_camera = True
            space.camera = camera
            space.lock_camera = False
            space.region_3d.view_camera_offset = (0, 0)
            space.region_3d.view_camera_zoom = 0
        else:
            space.shading.type = 'MATERIAL'
        space.region_3d.view_perspective = 'CAMERA'


def _add_items(collection, settings, data):
    atlas = _material('OBJMC Preview Atlas', (0.7, 0.7, 0.7, 1), settings.texture)
    skin_materials = {}
    for item in data:
        obj = _object(collection, 'Held · '+item['name'], item['vertices'], item['faces'], atlas, 'item')
        if (settings.auto_textures or item.get('use_skin_materials')) and item['materials']:
            obj.data.materials.clear()
            for original in item['materials']:
                if original is None:
                    obj.data.materials.append(atlas)
                    continue
                key = original.as_pointer()
                if key not in skin_materials:
                    material = original.copy()
                    material.name = 'OBJMC Preview Skin'
                    material['objmc_preview'] = True
                    skin_materials[key] = material
                obj.data.materials.append(skin_materials[key])
            for poly, index in zip(obj.data.polygons, item['material_indices']):
                poly.material_index = index
        uv_layer = obj.data.uv_layers.new(name='UVMap')
        for poly, face_uv in zip(obj.data.polygons, item['uvs']):
            for index, uv in zip(poly.loop_indices, face_uv):
                uv_layer.data[index].uv = uv


def _add_camera(collection, name):
    data = bpy.data.cameras.new(name)
    data.type = 'PERSP'
    data.sensor_fit = 'VERTICAL'
    data.clip_start = 0.01
    camera = bpy.data.objects.new(name, data)
    camera['objmc_role'] = 'camera'
    camera['objmc_preview_owned'] = True
    collection.objects.link(camera)
    return camera


def _add_stage(collection):
    ground_mat = _material('OBJMC Ground', (0.12, 0.19, 0.13, 1))
    _object(collection, 'Ground reference', [(-40,0,40), (40,0,40), (40,0,-60), (-40,0,-60)],
            [(0,1,2,3)], ground_mat, 'ground')
    data = bpy.data.lights.new('OBJMC Preview Light', 'AREA')
    data.energy, data.shape, data.size = 250, 'DISK', 4
    light = bpy.data.objects.new('OBJMC Preview Light', data)
    light['objmc_preview_owned'] = True
    collection.objects.link(light)
    light.location = (-2, 3, 1)
    light.rotation_euler = (Vector((0, -0.4, -1))-light.location).to_track_quat('-Z', 'Y').to_euler()


def remove_first_person(scene):
    camera = first_person_camera(scene)
    _restore_views(scene)
    # When a blend was saved with the preview open there is no in-memory view to restore.
    if camera is not None:
        for screen in bpy.data.screens:
            for area in screen.areas:
                for space in area.spaces:
                    if space.type == 'VIEW_3D' and space.use_local_camera and space.camera == camera:
                        space.region_3d.view_perspective = 'PERSP'
                        space.use_local_camera = False
                        space.camera = scene.camera
    if 'objmc_first_person_camera' in scene:
        if camera == scene['objmc_first_person_camera'] and camera is not None:
            _remove_preview_object(camera)
        del scene['objmc_first_person_camera']
    collection = _old_first_person_collection(scene)
    if collection is None:
        return
    for obj in list(collection.objects):
        if obj.get('objmc_preview_owned'):
            _remove_preview_object(obj)
        elif len(obj.users_collection) == 1:
            scene.collection.objects.link(obj)
    for child in list(collection.children):
        if child.name not in scene.collection.children:
            scene.collection.children.link(child)
    bpy.data.collections.remove(collection)
    if 'objmc_animation_status' in scene:
        del scene['objmc_animation_status']
    _remove_unused_materials()


def _create_first_person(context, scene):
    remove_first_person(scene)
    camera = _add_camera(scene.collection, 'OBJMC First Person')
    scene['objmc_first_person_camera'] = camera
    try:
        _position_first_person_camera(camera, scene.objmc)
        _show_camera(context, scene, camera)
        return scene
    except Exception:
        remove_first_person(scene)
        raise


def create_preview(context):
    source = source_scene(context)
    settings = source.objmc
    if settings.project_type == 'THIRD_PERSON':
        layer = source_layer(context, source)
        layer.update()
        objects = _mesh_sources(layer)
        if not objects:
            raise ValueError('No meshes in the source view layer.')
        data = snapshot(context, source, objects)
    for existing in list(bpy.data.scenes):
        if existing.objmc_source == source:
            return_windows_to_source(context, existing)
            _destroy(existing)
    if settings.project_type == 'FIRST_PERSON':
        return _create_first_person(context, source)
    scene = bpy.data.scenes.new('OBJMC · Third Person')
    scene.objmc_source = source
    scene['objmc_preview_type'] = settings.project_type
    scene['objmc_source_layer'] = layer.name
    try:
        scene.render.engine = 'BLENDER_EEVEE'
        scene.render.resolution_x, scene.render.resolution_y = 1280, 720
        scene.render.resolution_percentage = 100
        scene.view_settings.view_transform = 'Standard'
        scene.world = bpy.data.worlds.new('OBJMC Preview Sky')
        scene.world['objmc_preview_owned'] = True
        scene.world.use_nodes = True
        scene.world.node_tree.nodes['Background'].inputs['Color'].default_value = (0.30, 0.45, 0.65, 1)
        scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0.8
        _add_items(scene.collection, settings, data)
        _add_stage(scene.collection)
        camera = _add_camera(scene.collection, 'OBJMC Third Person')
        scene.camera = camera
        from .third_person import add_armor_stand
        add_armor_stand(scene)
        camera.location = (3, 2.6, 5)
        # Preview geometry is Minecraft Y-up.
        backward = (camera.location-Vector((0,1.5,0))).normalized()
        right = Vector((0,1,0)).cross(backward).normalized()
        up = backward.cross(right)
        camera.rotation_euler = Matrix((right, up, backward)).transposed().to_euler()
        update_preview(settings, context)
        _show_camera(context, scene)
        return scene
    except Exception:
        return_windows_to_source(context, scene)
        _destroy(scene)
        raise


def close_preview(context):
    scene = context.scene
    if scene.objmc_source:
        return_windows_to_source(context, scene)
        _destroy(scene)
    elif first_person_camera(scene) is not None:
        remove_first_person(scene)
    else:
        raise ValueError('Open an OBJMC preview first.')
