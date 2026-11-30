"""Toggle a pallet that blocks aisle A in Isaac Sim's warehouse.

Paste into Isaac Sim's Script Editor (Window > Script Editor) with the Carter
navigation scene open, set PALLET_XY to the middle of aisle A (the same frame as the
Nav2 map: read it off RViz with Publish Point), and run it. Running it again removes
the pallet. Set ACTION to "add" or "remove" to force one or the other.

It's a plain USD cube with collision, so Carter's RTX LiDAR sees it and nothing else
in the scene depends on it. Make it wide enough to fill the aisle, or Nav2 will
squeeze past and nothing gets learned.
"""
import omni.usd
from pxr import Gf, Sdf, UsdGeom, UsdPhysics, UsdShade

PALLET_PATH = "/World/demo_pallet"
PALLET_XY = (-6.0, -2.0)        # middle of aisle A, map frame (meters). MEASURE THIS.
PALLET_SIZE = (2.4, 1.2, 1.2)   # x, y, z in meters: x across the aisle
STAGE_TO_MAP_OFFSET = (0.0, 0.0)  # if the Nav2 map frame isn't the stage origin
ACTION = "toggle"               # "toggle" | "add" | "remove"

stage = omni.usd.get_context().get_stage()
meters_per_unit = UsdGeom.GetStageMetersPerUnit(stage) or 1.0
exists = stage.GetPrimAtPath(PALLET_PATH).IsValid()

if exists and ACTION in ("toggle", "remove"):
    stage.RemovePrim(PALLET_PATH)
    stage.RemovePrim(PALLET_PATH + "_mat")
    print(f"Removed pallet {PALLET_PATH}")
elif not exists and ACTION in ("toggle", "add"):
    cube = UsdGeom.Cube.Define(stage, PALLET_PATH)
    cube.CreateSizeAttr(1.0)
    sx, sy, sz = (s / meters_per_unit for s in PALLET_SIZE)
    x = (PALLET_XY[0] - STAGE_TO_MAP_OFFSET[0]) / meters_per_unit
    y = (PALLET_XY[1] - STAGE_TO_MAP_OFFSET[1]) / meters_per_unit
    xf = UsdGeom.XformCommonAPI(cube)
    xf.SetTranslate(Gf.Vec3d(x, y, sz / 2))
    xf.SetScale(Gf.Vec3f(sx, sy, sz))
    cube.CreateDisplayColorAttr([Gf.Vec3f(0.65, 0.48, 0.25)])
    UsdPhysics.CollisionAPI.Apply(cube.GetPrim())
    # Plain material so it renders the same in RTX modes.
    mat = UsdShade.Material.Define(stage, Sdf.Path(PALLET_PATH + "_mat"))
    shader = UsdShade.Shader.Define(stage, Sdf.Path(PALLET_PATH + "_mat/shader"))
    shader.CreateIdAttr("UsdPreviewSurface")
    shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(0.65, 0.48, 0.25))
    mat.CreateSurfaceOutput().ConnectToSource(shader.ConnectableAPI(), "surface")
    UsdShade.MaterialBindingAPI.Apply(cube.GetPrim()).Bind(mat)
    print(f"Added pallet at map ({PALLET_XY[0]}, {PALLET_XY[1]})")
else:
    print(f"Nothing to do: pallet {'present' if exists else 'absent'}, ACTION={ACTION}")
