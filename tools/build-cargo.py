"""Rebuild AI/SSISTLY's original container model and transparent hero still.

Run with a separate Blender process:
    blender --background --factory-startup --python tools/build-cargo.py
"""

import math
from pathlib import Path

import bpy
from mathutils import Vector


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "public" / "models"
OUT.mkdir(parents=True, exist_ok=True)
bpy.ops.object.select_all(action="SELECT")
bpy.ops.object.delete()


def paint(name, color, metallic=0.15, roughness=0.45):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    shader = material.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*color, 1)
    shader.inputs["Roughness"].default_value = roughness
    shader.inputs["Metallic"].default_value = metallic
    material.diffuse_color = (*color, 1)
    return material


orange = paint("Vermilion steel", (0.78, 0.117, 0.029), 0.25)
rail = paint("Raised edge paint", (0.89, 0.165, 0.044), 0.37)
dark_red = paint("Recessed enamel", (0.25, 0.027, 0.009), 0.25)
iron = paint("Graphite fittings", (0.063, 0.064, 0.067), 0.56)
metal = paint("Galvanized latches", (0.42, 0.43, 0.43), 0.73, 0.35)
ivory = paint("Painted lettering", (0.98, 0.935, 0.802), 0.02)
yellow = paint("Inspection label", (0.95, 0.56, 0.047))


def box(name, loc, size, material, bevel=0.0):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc)
    mesh = bpy.context.object
    mesh.name = name
    mesh.dimensions = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    mesh.data.materials.append(material)
    if bevel:
        modifier = mesh.modifiers.new("Folded steel edges", "BEVEL")
        modifier.width = bevel
        modifier.segments = 2
        modifier = mesh.modifiers.new("Panel normals", "WEIGHTED_NORMAL")
        modifier.keep_sharp = True
    return mesh


def rod(name, start, end, radius, material):
    start, end = Vector(start), Vector(end)
    delta = end - start
    bpy.ops.mesh.primitive_cylinder_add(vertices=10, radius=radius, depth=delta.length,
                                        location=(start + end) / 2)
    beam = bpy.context.object
    beam.name = name
    beam.rotation_euler = delta.to_track_quat("Z", "Y").to_euler()
    beam.data.materials.append(material)
    return beam


def sheet(name, rows, material):
    """Build a folded sheet from paired vertices along its cross-section."""
    vertices = [vertex for row in rows for vertex in row]
    faces = [(i, i+1, i+3, i+2) for i in range(0, len(vertices)-2, 2)]
    data = bpy.data.meshes.new(name)
    data.from_pydata(vertices, [], faces)
    data.materials.append(material)
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)


# The folded body, corner castings and closing gear are modeled individually.
box("Shell", (0, 0, 0), (5.94, 2.10, 2.17), orange, 0.025)
x0, x1 = -2.86, 2.86
pitch = (x1-x0) / 25
profile = [(0.00, 0), (0.16, 0), (0.31, 0.055), (0.71, 0.055),
           (0.84, 0), (1.00, 0)]
folds = []
for i in range(25):
    for fraction, offset in profile[:-1]:
        folds.append((x0 + (i+fraction)*pitch, offset))
folds.append((x1, 0))
for sign in (-1, 1):
    rows = [((x, sign*(1.055 + offset), -1.025),
             (x, sign*(1.055 + offset), 1.025)) for x, offset in folds]
    # Maintain outward-facing normals on both walls.
    if sign < 0:
        rows.reverse()
    sheet("Pressed side wall", rows, orange)
    for z in (-1.09, 1.09):
        box("Side rail", (0, sign*1.09, z), (5.98, 0.115, 0.13), rail, 0.014)
    for x in (-2.925, 2.925):
        box("Corner post", (x, sign*1.092, 0), (0.14, 0.125, 2.16), rail, 0.012)
for x in (-2.96, 2.96):
    for z in (-1.09, 1.09):
        box("End rail", (x, 0, z), (0.11, 2.26, 0.13), rail, 0.014)
        for y in (-1.083, 1.083):
            box("Cast corner", (x, y, z), (0.19, 0.17, 0.16), rail, 0.022)
            box("Lifting pocket", (x+math.copysign(0.097, x), y, z),
                (0.004, 0.083, 0.061), dark_red, 0.014)
            if z > 0:
                box("Top lifting pocket", (x, y, 1.173), (0.09, 0.072, 0.005), iron, 0.015)
top = [((x, -1.022, 1.095 + offset*0.65), (x, 1.022, 1.095 + offset*0.65)) for x, offset in folds]
sheet("Pressed roof", list(reversed(top)), rail)

for y in (-0.525, 0.525):
    box("Door leaf", (3.009, y, 0), (0.04, 1.025, 2.05), orange, 0.015)
    for z in (-0.74, -0.25, 0.25, 0.73):
        box("Door stiffener", (3.036, y, z), (0.044, 0.91, 0.19), rail, 0.025)
for y in (-0.84, -0.23, 0.23, 0.84):
    rod("Vertical locking rod", (3.085, y, -0.95), (3.085, y, 0.95), 0.0225, metal)
    for z in (-0.93, -0.52, 0.49, 0.93):
        box("Latch bracket", (3.079, y, z), (0.075, 0.103, 0.072), iron, 0.009)
    direction = 1 if y < 0 else -1
    rod("Lock handle", (3.118, y, -0.54), (3.118, y+0.19*direction, -0.57), 0.019, metal)
for z in (-0.82, -0.28, 0.31, 0.82):
    for y in (-1.014, 1.014):
        box("Hinge fitting", (3.053, y, z), (0.073, 0.127, 0.083), iron, 0.012)
box("Seal", (3.043, 0, 0), (0.014, 0.018, 2.02), dark_red)


font_dir = Path("C:/Windows/Fonts")
fonts = {}
for alias, filename in [("brand", "arialbi.ttf"), ("condensed", "bahnschrift.ttf"),
                        ("mono", "consolab.ttf")]:
    if (font_dir / filename).is_file():
        fonts[alias] = bpy.data.fonts.load(str(font_dir / filename))


def label(content, loc, size, font_name, rotation, material=ivory, max_width=None):
    curve = bpy.data.curves.new("Screen printed lettering", "FONT")
    curve.body, curve.size, curve.resolution_u = content, size, 3
    if font_name in fonts:
        curve.font = fonts[font_name]
    obj = bpy.data.objects.new(content, curve)
    bpy.context.collection.objects.link(obj)
    obj.location, obj.rotation_euler = loc, rotation
    curve.materials.append(material)
    if max_width:
        bpy.context.view_layer.update()
        width = max(p[0] for p in obj.bound_box)-min(p[0] for p in obj.bound_box)
        obj.scale = (max_width / width,) * 3
    return obj


side_rotation = (math.pi/2, 0, 0)
end_rotation = (math.pi/2, 0, math.pi/2)
label("AI/SSISTLY", (-2.42, -1.116, -0.11), 0.48, "brand", side_rotation, max_width=3.42)
label("INTERMODAL", (-2.395, -1.117, -0.4), 0.117, "mono", side_rotation)
label("ASLU  240 018  7", (1.31, -1.116, 0.76), 0.108, "mono", side_rotation)
label("22G1", (1.31, -1.116, 0.605), 0.104, "mono", side_rotation)
for x in (-2.39, 1.89):
    box("Reflective tape", (x, -1.153, -1.075), (0.23, 0.006, 0.028), ivory)
box("Hazard plate", (3.114, -0.54, 0.48), (0.008, 0.17, 0.17), yellow, 0.006)
label("!", (3.124, -0.565, 0.436), 0.135, "brand", end_rotation, iron)
label("ASLU", (3.066, 0.35, 0.71), 0.122, "mono", end_rotation)
label("240018 7", (3.067, 0.35, 0.56), 0.097, "mono", end_rotation)
label("22G1", (3.067, 0.35, 0.42), 0.095, "mono", end_rotation)
for i, line in enumerate(("MAX GR.", "TARE", "NET", "CU. CAP.")):
    label(line, (3.062, 0.34, 0.12-i*0.085), 0.056, "mono", end_rotation)

# Apply bevels and lettering, and batch geometry by paint to keep draw calls low.
bpy.ops.object.select_all(action="SELECT")
bpy.context.view_layer.objects.active = next(iter(bpy.context.selected_objects))
bpy.ops.object.convert(target="MESH")
bpy.ops.object.join()
model = bpy.context.object
model.name = "AI-SSISTLY intermodal container"
bpy.context.scene.cursor.location = (0, 0, 0)
bpy.ops.object.origin_set(type="ORIGIN_CURSOR")
bpy.ops.export_scene.gltf(filepath=str(OUT / "AISSISTLY-container.glb"),
                          export_format="GLB", use_selection=True,
                          export_animations=False, export_yup=True)


def face(obj, target=(0, 0, 0)):
    obj.rotation_euler = (Vector(target)-obj.location).to_track_quat("-Z", "Y").to_euler()


def softbox(name, xyz, power, size, color):
    data = bpy.data.lights.new(name, "AREA")
    data.energy, data.shape, data.size, data.color = power, "DISK", size, color
    light = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(light)
    light.location = xyz
    face(light)


softbox("Long key", (-3, -6, 7), 680, 6, (1, 0.91, 0.77))
softbox("End fill", (6, -2, 3), 270, 5, (0.71, 0.82, 1))
softbox("Roof rim", (1, 4, 6), 770, 4, (1, 0.81, 0.61))
scene = bpy.context.scene
scene.world.use_nodes = True
scene.world.node_tree.nodes.get("Background").inputs[0].default_value = (0.25, 0.28, 0.32, 1)
scene.world.node_tree.nodes.get("Background").inputs[1].default_value = 0.5
bpy.ops.object.camera_add(location=(8.6, -13.0, 6.4))
scene.camera = bpy.context.object
scene.camera.data.type = "ORTHO"
scene.camera.data.ortho_scale = 7.24
face(scene.camera)
scene.render.engine = "CYCLES"
scene.cycles.samples = 10
scene.cycles.use_denoising = True
scene.render.film_transparent = True
scene.view_settings.view_transform = "AgX"
scene.render.resolution_x, scene.render.resolution_y = 950, 595
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "WEBP"
scene.render.image_settings.color_mode = "RGBA"
scene.render.image_settings.quality = 91
scene.render.filepath = str(OUT / "AISSISTLY-container.webp")
bpy.ops.render.render(write_still=True)
