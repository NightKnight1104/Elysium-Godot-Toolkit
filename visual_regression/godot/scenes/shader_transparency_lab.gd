extends Node3D
## Second standalone 3D visual regression test scene focusing on synthetic RGBA
## test-chart textures, layered alpha compositing, and procedural rim-grid shaders.

var _seed: int = 1337
var _variant: String = "baseline"
var _content_root: Node3D = null


func _ready() -> void:
	_rebuild_scene()


func apply_visual_regression_context(ctx: Dictionary) -> void:
	_seed = int(ctx.get("seed", 1337))
	_variant = str(ctx.get("variant", "baseline"))
	if is_inside_tree():
		_rebuild_scene()


func _rebuild_scene() -> void:
	if _content_root != null and is_instance_valid(_content_root):
		remove_child(_content_root)
		_content_root.free()

	_content_root = Node3D.new()
	_content_root.name = "LabContent"
	add_child(_content_root)

	var env: Environment = Environment.new()
	env.background_mode = Environment.BG_COLOR
	env.background_color = Color(0.11, 0.13, 0.18)
	env.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
	env.ambient_light_color = Color(0.75, 0.80, 0.90)
	env.ambient_light_energy = 0.55

	var world_env: WorldEnvironment = WorldEnvironment.new()
	world_env.environment = env
	_content_root.add_child(world_env)

	var key_light: DirectionalLight3D = DirectionalLight3D.new()
	key_light.shadow_enabled = true
	key_light.light_energy = 1.25
	key_light.rotation_degrees = Vector3(-42.0, 28.0, 0.0)
	_content_root.add_child(key_light)

	_build_color_chart_panel(_content_root)
	_build_shader_torus(_content_root)
	_build_layered_alpha_discs(_content_root)
	_build_cameras(_content_root)


func _create_synthetic_chart_texture() -> ImageTexture:
	var size: int = 128
	var img: Image = Image.create_empty(size, size, false, Image.FORMAT_RGBA8)
	var swatches: Array[Color] = [
		Color(0.90, 0.22, 0.22, 1.0),
		Color(0.22, 0.82, 0.36, 1.0),
		Color(0.20, 0.48, 0.92, 1.0),
		Color(0.94, 0.82, 0.20, 1.0),
	]
	for y in range(size):
		for x in range(size):
			var qx: int = 0 if x < (size / 2) else 1
			var qy: int = 0 if y < (size / 2) else 2
			var base: Color = swatches[qx + qy]
			var border: bool = (x % 32 < 2) or (y % 32 < 2)
			img.set_pixel(x, y, Color(0.08, 0.09, 0.11, 1.0) if border else base)
	return ImageTexture.create_from_image(img)


func _build_color_chart_panel(parent: Node3D) -> void:
	var quad: QuadMesh = QuadMesh.new()
	quad.size = Vector2(2.6, 2.6)

	var mat: StandardMaterial3D = StandardMaterial3D.new()
	mat.albedo_texture = _create_synthetic_chart_texture()
	mat.roughness = 0.45
	if _variant == "minor_subthreshold":
		mat.albedo_color = Color(0.992, 0.992, 1.0, 1.0)

	var inst: MeshInstance3D = MeshInstance3D.new()
	inst.name = "SyntheticColorChart"
	inst.mesh = quad
	inst.material_override = mat
	inst.position = Vector3(-1.35, 1.35, -0.8)
	inst.rotation_degrees = Vector3(0.0, 14.0, 0.0)
	parent.add_child(inst)


func _build_shader_torus(parent: Node3D) -> void:
	var torus: TorusMesh = TorusMesh.new()
	torus.inner_radius = 0.42
	torus.outer_radius = 0.92
	torus.rings = 36
	torus.ring_segments = 24

	var shader: Shader = Shader.new()
	shader.code = """
shader_type spatial;
uniform vec3 rim_color : source_color = vec3(0.25, 0.90, 0.95);
uniform vec3 core_color : source_color = vec3(0.22, 0.18, 0.48);
uniform float grid_scale = 10.0;

void fragment() {
	float fresnel = pow(1.0 - clamp(dot(NORMAL, VIEW), 0.0, 1.0), 2.2);
	float gx = step(0.82, fract(UV.x * grid_scale));
	float gy = step(0.82, fract(UV.y * grid_scale));
	float grid = clamp(gx + gy, 0.0, 1.0);
	vec3 col = mix(core_color, rim_color, clamp(fresnel + grid * 0.45, 0.0, 1.0));
	ALBEDO = col;
	ROUGHNESS = 0.25;
	EMISSION = rim_color * (fresnel * 0.35);
}
"""
	var smat: ShaderMaterial = ShaderMaterial.new()
	smat.shader = shader
	if _variant == "shader_regression":
		smat.set_shader_parameter("rim_color", Color(1.0, 0.20, 0.10))
		smat.set_shader_parameter("grid_scale", 2.5)

	var inst: MeshInstance3D = MeshInstance3D.new()
	inst.name = "RimGridTorus"
	inst.mesh = torus
	inst.material_override = smat
	inst.position = Vector3(1.25, 1.20, -0.25)
	inst.rotation_degrees = Vector3(58.0, -24.0, 12.0)
	parent.add_child(inst)


func _build_layered_alpha_discs(parent: Node3D) -> void:
	var cyl: CylinderMesh = CylinderMesh.new()
	cyl.top_radius = 0.65
	cyl.bottom_radius = 0.65
	cyl.height = 0.04

	var colors: Array[Color] = [
		Color(0.95, 0.30, 0.42, 0.52),
		Color(0.24, 0.88, 0.64, 0.52),
	]
	for idx in range(colors.size()):
		var mat: StandardMaterial3D = StandardMaterial3D.new()
		mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
		mat.albedo_color = colors[idx]
		mat.roughness = 0.20

		var disc: MeshInstance3D = MeshInstance3D.new()
		disc.name = "AlphaDisc_%d" % idx
		disc.mesh = cyl
		disc.material_override = mat
		disc.position = Vector3(
			-0.35 + float(idx) * 0.55, 1.15 + float(idx) * 0.18, 0.85 + float(idx) * 0.35
		)
		disc.rotation_degrees = Vector3(90.0, 0.0, 0.0)
		parent.add_child(disc)


func _build_cameras(parent: Node3D) -> void:
	var cam_front: Camera3D = Camera3D.new()
	cam_front.name = "front_angle"
	cam_front.fov = 48.0
	cam_front.look_at_from_position(
		Vector3(0.1, 1.55, 4.25), Vector3(-0.05, 1.25, -0.2), Vector3.UP
	)
	cam_front.current = true
	parent.add_child(cam_front)

	var cam_alpha: Camera3D = Camera3D.new()
	cam_alpha.name = "layered_alpha"
	cam_alpha.fov = 38.0
	cam_alpha.look_at_from_position(
		Vector3(-0.85, 1.35, 3.10), Vector3(-0.25, 1.25, 0.2), Vector3.UP
	)
	parent.add_child(cam_alpha)
