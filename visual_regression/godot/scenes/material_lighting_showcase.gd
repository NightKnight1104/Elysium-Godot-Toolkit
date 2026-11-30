extends Node3D
## Procedural 3D showcase scene demonstrating PBR roughness/metallic sweeps,
## direct + sky/ambient indirect lighting, directional shadows, alpha transparency,
## custom spatial shader effects, multiple camera angles, and controlled perturbations.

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
	_content_root.name = "ContentRoot"
	add_child(_content_root)

	var rng: RandomNumberGenerator = RandomNumberGenerator.new()
	rng.seed = _seed

	_setup_environment_and_lights(_content_root)
	_setup_checker_floor_and_backdrop(_content_root)
	_setup_pbr_spheres(_content_root, rng)
	_setup_transparent_glass_and_shader_pillar(_content_root)
	_setup_cameras(_content_root)


func _setup_environment_and_lights(parent: Node3D) -> void:
	var sky_mat: ProceduralSkyMaterial = ProceduralSkyMaterial.new()
	sky_mat.sky_top_color = Color(0.16, 0.28, 0.52)
	sky_mat.sky_horizon_color = Color(0.58, 0.68, 0.80)
	sky_mat.ground_bottom_color = Color(0.10, 0.11, 0.14)
	sky_mat.ground_horizon_color = Color(0.32, 0.35, 0.40)

	var sky: Sky = Sky.new()
	sky.sky_material = sky_mat
	sky.radiance_size = Sky.RADIANCE_SIZE_64

	var env: Environment = Environment.new()
	env.background_mode = Environment.BG_SKY
	env.sky = sky
	env.ambient_light_source = Environment.AMBIENT_SOURCE_SKY
	env.ambient_light_sky_contribution = 0.65
	env.ambient_light_energy = 0.85
	env.reflected_light_source = Environment.REFLECTION_SOURCE_SKY
	env.tonemap_mode = Environment.TONE_MAPPER_FILMIC

	var world_env: WorldEnvironment = WorldEnvironment.new()
	world_env.environment = env
	parent.add_child(world_env)

	var sun: DirectionalLight3D = DirectionalLight3D.new()
	sun.name = "KeyDirectionalLight"
	sun.light_color = Color(1.0, 0.96, 0.90)
	sun.light_energy = 1.35
	sun.shadow_enabled = true
	sun.directional_shadow_max_distance = 32.0
	sun.rotation_degrees = Vector3(-48.0, -34.0, 0.0)

	var fill: OmniLight3D = OmniLight3D.new()
	fill.name = "IndirectBounceFill"
	fill.position = Vector3(-3.2, 2.4, 2.8)
	fill.omni_range = 12.0
	fill.light_color = Color(0.45, 0.68, 1.0)
	fill.light_energy = 0.75

	if _variant == "minor_subthreshold":
		# Tiny controlled fill-light energy nudge (~1-2/255 intensity shift on lit surfaces)
		fill.light_energy = 0.785
	elif _variant == "lighting_regression":
		# Clear lighting & shadow regression: shadows disabled, key light shifted & tinted
		sun.shadow_enabled = false
		sun.light_color = Color(1.0, 0.42, 0.25)
		sun.light_energy = 2.45
		sun.rotation_degrees = Vector3(-18.0, 52.0, 0.0)

	parent.add_child(sun)
	parent.add_child(fill)


func _create_checker_texture() -> ImageTexture:
	var size: int = 128
	var tile: int = 16
	var img: Image = Image.create_empty(size, size, false, Image.FORMAT_RGB8)
	for y in range(size):
		for x in range(size):
			var even: bool = (((x / tile) + (y / tile)) % 2) == 0
			var col: Color = Color(0.76, 0.78, 0.82) if even else Color(0.24, 0.27, 0.33)
			img.set_pixel(x, y, col)
	return ImageTexture.create_from_image(img)


func _setup_checker_floor_and_backdrop(parent: Node3D) -> void:
	var floor_mesh: PlaneMesh = PlaneMesh.new()
	floor_mesh.size = Vector2(14.0, 14.0)

	var floor_mat: StandardMaterial3D = StandardMaterial3D.new()
	floor_mat.albedo_texture = _create_checker_texture()
	floor_mat.uv1_scale = Vector3(4.0, 4.0, 1.0)
	floor_mat.roughness = 0.65
	floor_mat.metallic = 0.05

	var floor_inst: MeshInstance3D = MeshInstance3D.new()
	floor_inst.name = "CheckerFloor"
	floor_inst.mesh = floor_mesh
	floor_inst.material_override = floor_mat
	parent.add_child(floor_inst)

	var wall_mesh: BoxMesh = BoxMesh.new()
	wall_mesh.size = Vector3(11.0, 3.4, 0.25)
	var wall_mat: StandardMaterial3D = StandardMaterial3D.new()
	wall_mat.albedo_color = Color(0.20, 0.24, 0.30)
	wall_mat.roughness = 0.82

	var wall: MeshInstance3D = MeshInstance3D.new()
	wall.name = "BackdropWall"
	wall.mesh = wall_mesh
	wall.material_override = wall_mat
	wall.position = Vector3(0.0, 1.7, -3.1)
	parent.add_child(wall)


func _setup_pbr_spheres(parent: Node3D, rng: RandomNumberGenerator) -> void:
	var roughness_steps: Array[float] = [0.08, 0.28, 0.50, 0.72, 0.94]
	var sphere_mesh: SphereMesh = SphereMesh.new()
	sphere_mesh.radius = 0.48
	sphere_mesh.height = 0.96
	sphere_mesh.radial_segments = 32
	sphere_mesh.rings = 16

	for idx in range(roughness_steps.size()):
		var x_pos: float = -2.8 + float(idx) * 1.4
		var rough: float = roughness_steps[idx]
		var hue_jitter: float = rng.randf_range(-0.015, 0.015)

		# Front row: Metallic PBR spheres
		var metal_mat: StandardMaterial3D = StandardMaterial3D.new()
		metal_mat.metallic = 1.0
		metal_mat.roughness = rough
		metal_mat.albedo_color = Color.from_hsv(0.11 + hue_jitter, 0.58, 0.95)

		var metal_sphere: MeshInstance3D = MeshInstance3D.new()
		metal_sphere.name = "MetallicSphere_%d" % idx
		metal_sphere.mesh = sphere_mesh
		metal_sphere.material_override = metal_mat
		metal_sphere.position = Vector3(x_pos, 0.50, 0.55)
		parent.add_child(metal_sphere)

		# Back row: Dielectric (non-metallic) PBR spheres
		var diel_mat: StandardMaterial3D = StandardMaterial3D.new()
		diel_mat.metallic = 0.0
		diel_mat.roughness = rough
		diel_mat.albedo_color = Color.from_hsv(0.56 + float(idx) * 0.05 + hue_jitter, 0.72, 0.88)

		var diel_sphere: MeshInstance3D = MeshInstance3D.new()
		diel_sphere.name = "DielectricSphere_%d" % idx
		diel_sphere.mesh = sphere_mesh
		diel_sphere.material_override = diel_mat
		diel_sphere.position = Vector3(x_pos, 0.50, -1.05)
		parent.add_child(diel_sphere)


func _setup_transparent_glass_and_shader_pillar(parent: Node3D) -> void:
	# Alpha-blended tinted glass panel in front of right-side spheres
	var glass_mesh: BoxMesh = BoxMesh.new()
	glass_mesh.size = Vector3(2.2, 1.45, 0.08)

	var glass_mat: StandardMaterial3D = StandardMaterial3D.new()
	if _variant == "transparency_regression":
		# Regression: broken alpha state renders opaque magenta slab
		glass_mat.transparency = BaseMaterial3D.TRANSPARENCY_DISABLED
		glass_mat.albedo_color = Color(0.92, 0.14, 0.76, 1.0)
	else:
		glass_mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
		glass_mat.albedo_color = Color(0.18, 0.76, 0.96, 0.46)
	glass_mat.roughness = 0.12
	glass_mat.metallic = 0.10

	var glass_panel: MeshInstance3D = MeshInstance3D.new()
	glass_panel.name = "TransparentGlassPanel"
	glass_panel.mesh = glass_mesh
	glass_panel.material_override = glass_mat
	glass_panel.position = Vector3(1.85, 0.82, 1.55)
	glass_panel.rotation_degrees = Vector3(0.0, -14.0, 0.0)
	parent.add_child(glass_panel)

	# Custom deterministic spatial shader pillar on left
	var pillar_mesh: CylinderMesh = CylinderMesh.new()
	pillar_mesh.top_radius = 0.42
	pillar_mesh.bottom_radius = 0.48
	pillar_mesh.height = 1.85

	var shader: Shader = Shader.new()
	shader.code = """
shader_type spatial;
uniform float band_freq = 12.0;
uniform vec3 color_a : source_color = vec3(0.12, 0.82, 0.68);
uniform vec3 color_b : source_color = vec3(0.16, 0.24, 0.62);

void fragment() {
	float stripe = 0.5 + 0.5 * cos(UV.y * band_freq * 6.2831853 + UV.x * 6.2831853);
	vec3 col = mix(color_a, color_b, stripe);
	ALBEDO = col;
	ROUGHNESS = 0.32;
	METALLIC = 0.20;
	EMISSION = col * 0.22;
}
"""
	var shader_mat: ShaderMaterial = ShaderMaterial.new()
	shader_mat.shader = shader
	if _variant == "shader_regression":
		shader_mat.set_shader_parameter("band_freq", 3.0)
		shader_mat.set_shader_parameter("color_a", Color(0.98, 0.15, 0.12))
		shader_mat.set_shader_parameter("color_b", Color(0.95, 0.88, 0.10))

	var pillar: MeshInstance3D = MeshInstance3D.new()
	pillar.name = "ShaderPillar"
	pillar.mesh = pillar_mesh
	pillar.material_override = shader_mat
	pillar.position = Vector3(-3.85, 0.925, -0.35)
	parent.add_child(pillar)


func _setup_cameras(parent: Node3D) -> void:
	var cam_overview: Camera3D = Camera3D.new()
	cam_overview.name = "overview"
	cam_overview.fov = 50.0
	cam_overview.look_at_from_position(
		Vector3(0.0, 2.75, 5.45), Vector3(-0.2, 0.65, -0.3), Vector3.UP
	)
	cam_overview.current = true
	parent.add_child(cam_overview)

	var cam_closeup: Camera3D = Camera3D.new()
	cam_closeup.name = "materials_closeup"
	cam_closeup.fov = 36.0
	cam_closeup.look_at_from_position(
		Vector3(-0.4, 1.35, 3.15), Vector3(-0.2, 0.48, -0.25), Vector3.UP
	)
	parent.add_child(cam_closeup)

	var cam_ortho: Camera3D = Camera3D.new()
	cam_ortho.name = "ortho_top"
	cam_ortho.projection = Camera3D.PROJECTION_ORTHOGONAL
	cam_ortho.size = 7.4
	cam_ortho.look_at_from_position(Vector3(0.0, 6.2, 3.6), Vector3(-0.2, 0.4, -0.3), Vector3.UP)
	parent.add_child(cam_ortho)
