extends Node3D
## Standalone PBR Material Preview Studio showcasing:
## - Hero Sphere, Cube, and angled Swatch Plane with the target `.tres` material
## - Normal-map vs flat-normal comparison spheres under multi-directional lighting
## - Metallic / non-metallic roughness reference gallery + alpha glass reference
## - Multiple configurable camera viewpoints (`hero_turntable`, `normal_comparison`, `gallery_wide`)

var _target_material: BaseMaterial3D = null
var _studio_root: Node3D = null


func _ready() -> void:
	_rebuild_studio()


func set_preview_material(material: BaseMaterial3D) -> void:
	_target_material = material
	if is_inside_tree():
		_rebuild_studio()


func activate_camera(camera_name: String) -> bool:
	if _studio_root == null:
		return false
	var found: Camera3D = null
	for child in _studio_root.get_children():
		if child is Camera3D:
			child.current = false
			if child.name == camera_name:
				found = child
	if found == null:
		return false
	found.current = true
	found.make_current()
	return true


func _rebuild_studio() -> void:
	if _studio_root != null and is_instance_valid(_studio_root):
		remove_child(_studio_root)
		_studio_root.free()

	_studio_root = Node3D.new()
	_studio_root.name = "StudioRoot"
	add_child(_studio_root)

	var active_mat: BaseMaterial3D = (
		_target_material if _target_material != null else _create_default_synthetic_material()
	)
	_setup_lighting(_studio_root)
	_setup_stage_floor(_studio_root)
	_setup_hero_primitives(_studio_root, active_mat)
	_setup_normal_comparison_pair(_studio_root, active_mat)
	_setup_reference_material_gallery(_studio_root)
	_setup_cameras(_studio_root)


func _create_default_synthetic_material() -> StandardMaterial3D:
	var size: int = 64
	var alb_img: Image = Image.create_empty(size, size, false, Image.FORMAT_RGB8)
	var nrm_img: Image = Image.create_empty(size, size, false, Image.FORMAT_RGB8)
	for y in range(size):
		for x in range(size):
			var stripe: bool = ((x / 8 + y / 8) % 2) == 0
			alb_img.set_pixel(x, y, Color(0.78, 0.52, 0.24) if stripe else Color(0.56, 0.36, 0.18))
			var nx: float = sin(float(x) * 0.3927) * 0.45
			var ny: float = cos(float(y) * 0.3927) * 0.45
			var nz: float = sqrt(maxf(0.01, 1.0 - nx * nx - ny * ny))
			nrm_img.set_pixel(x, y, Color(nx * 0.5 + 0.5, ny * 0.5 + 0.5, nz * 0.5 + 0.5))

	var mat: StandardMaterial3D = StandardMaterial3D.new()
	mat.albedo_texture = ImageTexture.create_from_image(alb_img)
	mat.metallic = 0.85
	mat.roughness = 0.28
	mat.normal_enabled = true
	mat.normal_texture = ImageTexture.create_from_image(nrm_img)
	return mat


func _setup_lighting(parent: Node3D) -> void:
	var sky_mat: ProceduralSkyMaterial = ProceduralSkyMaterial.new()
	sky_mat.sky_top_color = Color(0.14, 0.24, 0.44)
	sky_mat.sky_horizon_color = Color(0.56, 0.64, 0.76)
	sky_mat.ground_bottom_color = Color(0.08, 0.09, 0.12)

	var sky: Sky = Sky.new()
	sky.sky_material = sky_mat
	sky.radiance_size = Sky.RADIANCE_SIZE_64

	var env: Environment = Environment.new()
	env.background_mode = Environment.BG_SKY
	env.sky = sky
	env.ambient_light_source = Environment.AMBIENT_SOURCE_SKY
	env.ambient_light_energy = 0.80
	env.reflected_light_source = Environment.REFLECTION_SOURCE_SKY
	env.tonemap_mode = Environment.TONE_MAPPER_FILMIC

	var wenv: WorldEnvironment = WorldEnvironment.new()
	wenv.environment = env
	parent.add_child(wenv)

	var key_light: DirectionalLight3D = DirectionalLight3D.new()
	key_light.name = "KeyLight"
	key_light.light_color = Color(1.0, 0.96, 0.90)
	key_light.light_energy = 1.40
	key_light.shadow_enabled = true
	key_light.rotation_degrees = Vector3(-44.0, -36.0, 0.0)
	parent.add_child(key_light)

	var rim_light: DirectionalLight3D = DirectionalLight3D.new()
	rim_light.name = "GrazingRimLight"
	rim_light.light_color = Color(0.55, 0.76, 1.0)
	rim_light.light_energy = 0.65
	rim_light.shadow_enabled = false
	rim_light.rotation_degrees = Vector3(-20.0, 135.0, 0.0)
	parent.add_child(rim_light)


func _setup_stage_floor(parent: Node3D) -> void:
	var floor_mesh: PlaneMesh = PlaneMesh.new()
	floor_mesh.size = Vector2(16.0, 16.0)
	var floor_mat: StandardMaterial3D = StandardMaterial3D.new()
	floor_mat.albedo_color = Color(0.16, 0.18, 0.22)
	floor_mat.roughness = 0.78
	var floor_inst: MeshInstance3D = MeshInstance3D.new()
	floor_inst.mesh = floor_mesh
	floor_inst.material_override = floor_mat
	parent.add_child(floor_inst)


func _setup_hero_primitives(parent: Node3D, mat: BaseMaterial3D) -> void:
	var sphere: SphereMesh = SphereMesh.new()
	sphere.radius = 0.72
	sphere.height = 1.44
	sphere.radial_segments = 40
	sphere.rings = 20
	var hero_sphere: MeshInstance3D = MeshInstance3D.new()
	hero_sphere.name = "HeroSphere"
	hero_sphere.mesh = sphere
	hero_sphere.material_override = mat
	hero_sphere.position = Vector3(-1.35, 0.75, 0.35)
	parent.add_child(hero_sphere)

	var cube: BoxMesh = BoxMesh.new()
	cube.size = Vector3(1.15, 1.15, 1.15)
	var hero_cube: MeshInstance3D = MeshInstance3D.new()
	hero_cube.name = "HeroCube"
	hero_cube.mesh = cube
	hero_cube.material_override = mat
	hero_cube.position = Vector3(0.35, 0.60, 0.30)
	hero_cube.rotation_degrees = Vector3(0.0, 28.0, 0.0)
	parent.add_child(hero_cube)

	var swatch: PlaneMesh = PlaneMesh.new()
	swatch.size = Vector2(1.35, 1.35)
	var hero_plane: MeshInstance3D = MeshInstance3D.new()
	hero_plane.name = "HeroSwatchPlane"
	hero_plane.mesh = swatch
	hero_plane.material_override = mat
	hero_plane.position = Vector3(2.05, 0.72, 0.25)
	hero_plane.rotation_degrees = Vector3(58.0, -16.0, 0.0)
	parent.add_child(hero_plane)


func _setup_normal_comparison_pair(parent: Node3D, mat: BaseMaterial3D) -> void:
	var sphere: SphereMesh = SphereMesh.new()
	sphere.radius = 0.55
	sphere.height = 1.10

	var with_norm: MeshInstance3D = MeshInstance3D.new()
	with_norm.name = "CompareWithNormal"
	with_norm.mesh = sphere
	with_norm.material_override = mat
	with_norm.position = Vector3(-0.75, 0.58, 3.25)
	parent.add_child(with_norm)

	var flat_copy: BaseMaterial3D = mat.duplicate() as BaseMaterial3D
	flat_copy.normal_enabled = false
	flat_copy.heightmap_enabled = false

	var without_norm: MeshInstance3D = MeshInstance3D.new()
	without_norm.name = "CompareWithoutNormal"
	without_norm.mesh = sphere
	without_norm.material_override = flat_copy
	without_norm.position = Vector3(0.75, 0.58, 3.25)
	parent.add_child(without_norm)


func _setup_reference_material_gallery(parent: Node3D) -> void:
	var ref_sphere: SphereMesh = SphereMesh.new()
	ref_sphere.radius = 0.36
	ref_sphere.height = 0.72
	var roughnesses: Array[float] = [0.08, 0.35, 0.65, 0.92]
	for idx in range(roughnesses.size()):
		var m_ref: StandardMaterial3D = StandardMaterial3D.new()
		m_ref.metallic = 1.0 if (idx % 2 == 0) else 0.0
		m_ref.roughness = roughnesses[idx]
		m_ref.albedo_color = (
			Color(0.86, 0.88, 0.92) if m_ref.metallic > 0.5 else Color(0.24, 0.58, 0.86)
		)
		var inst: MeshInstance3D = MeshInstance3D.new()
		inst.mesh = ref_sphere
		inst.material_override = m_ref
		inst.position = Vector3(-1.8 + float(idx) * 1.0, 0.38, -1.45)
		parent.add_child(inst)

	var glass_box: BoxMesh = BoxMesh.new()
	glass_box.size = Vector3(0.75, 0.75, 0.20)
	var glass_mat: StandardMaterial3D = StandardMaterial3D.new()
	glass_mat.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
	glass_mat.albedo_color = Color(0.22, 0.82, 0.92, 0.45)
	glass_mat.roughness = 0.10
	var glass_inst: MeshInstance3D = MeshInstance3D.new()
	glass_inst.mesh = glass_box
	glass_inst.material_override = glass_mat
	glass_inst.position = Vector3(2.15, 0.42, -1.35)
	parent.add_child(glass_inst)


func _setup_cameras(parent: Node3D) -> void:
	var cam_hero: Camera3D = Camera3D.new()
	cam_hero.name = "hero_turntable"
	cam_hero.fov = 46.0
	cam_hero.look_at_from_position(
		Vector3(0.35, 2.05, 4.15), Vector3(0.30, 0.62, -0.15), Vector3.UP
	)
	cam_hero.current = true
	parent.add_child(cam_hero)

	var cam_norm: Camera3D = Camera3D.new()
	cam_norm.name = "normal_comparison"
	cam_norm.fov = 38.0
	cam_norm.look_at_from_position(Vector3(0.0, 1.15, 5.55), Vector3(0.0, 0.58, 3.25), Vector3.UP)
	parent.add_child(cam_norm)

	var cam_wide: Camera3D = Camera3D.new()
	cam_wide.name = "gallery_wide"
	cam_wide.fov = 54.0
	cam_wide.look_at_from_position(Vector3(-2.6, 2.8, 4.6), Vector3(0.2, 0.55, 0.2), Vector3.UP)
	parent.add_child(cam_wide)
