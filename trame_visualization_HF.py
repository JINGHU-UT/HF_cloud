import os
import argparse
import xml.etree.ElementTree as ET
import asyncio
import logging
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

from trame.app import get_server
from trame.ui.vuetify import SinglePageWithDrawerLayout
from trame.widgets import vtk, vuetify

from trame_vtk.modules.vtk.serializers import configure_serializer

from vtkmodules.vtkCommonDataModel import vtkDataObject, vtkBoundingBox
from vtkmodules.vtkIOXML import vtkXMLUnstructuredGridReader
from vtkmodules.vtkRenderingAnnotation import vtkCubeAxesActor, vtkScalarBarActor
from vtkmodules.vtkRenderingCore import (
    vtkActor, vtkDataSetMapper, vtkRenderer, vtkRenderWindow, vtkRenderWindowInteractor
)


from vtkmodules.vtkInteractionStyle import vtkInteractorStyleSwitch
import vtkmodules.vtkRenderingOpenGL2

# !!!
from threading import Timer


# Add this import at the top of your file!!!
from vtkmodules.vtkRenderingCore import vtkColorTransferFunction


_reload_timer = None


logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

configure_serializer(encode_lut=True, skip_light=True)


class Representation: Points, Wireframe, Surface, SurfaceWithEdges = range(4)
# class LookupTable: Rainbow, Inverted_Rainbow, Greyscale, Inverted_Greyscale = range(4)

# Add Viridis and Coolwarm to the list
class LookupTable: Rainbow, Inverted_Rainbow, Greyscale, Inverted_Greyscale, Viridis, Coolwarm = range(6)

# --- VTK Pipeline ---
renderer = vtkRenderer(); renderer.SetBackground(1.0, 1.0, 1.0)
renderWindow = vtkRenderWindow(); renderWindow.AddRenderer(renderer)
renderWindowInteractor = vtkRenderWindowInteractor(); renderWindowInteractor.SetRenderWindow(renderWindow)
renderWindowInteractor.GetInteractorStyle().SetCurrentStyleToTrackballCamera()

timeseries_reader, timeseries_mapper, timeseries_actor = vtkXMLUnstructuredGridReader(), vtkDataSetMapper(), vtkActor()
timeseries_mapper.SetInputConnection(timeseries_reader.GetOutputPort()); timeseries_actor.SetMapper(timeseries_mapper)
renderer.AddActor(timeseries_actor)
# ; timeseries_mapper.GetLookupTable().SetHueRange(0.666, 0.0)

prod_reader, prod_mapper, prod_actor = vtkXMLUnstructuredGridReader(), vtkDataSetMapper(), vtkActor()
prod_mapper.SetInputConnection(prod_reader.GetOutputPort()); prod_actor.SetMapper(prod_mapper)
renderer.AddActor(prod_actor)
# ; prod_mapper.GetLookupTable().SetHueRange(0.666, 0.0)

wellbore_reader, wellbore_mapper, wellbore_actor = vtkXMLUnstructuredGridReader(), vtkDataSetMapper(), vtkActor()
wellbore_mapper.SetInputConnection(wellbore_reader.GetOutputPort()); wellbore_actor.SetMapper(wellbore_mapper)
renderer.AddActor(wellbore_actor); wellbore_actor.GetProperty().SetColor(0.5, 0.5, 0.5); wellbore_mapper.SetScalarVisibility(False)

cube_axes = vtkCubeAxesActor(); renderer.AddActor(cube_axes)
cube_axes.SetXLabelFormat("%6.1f"); cube_axes.SetYLabelFormat("%6.1f"); cube_axes.SetZLabelFormat("%6.1f")
cube_axes.SetFlyModeToOuterEdges()

# Create the color legend (Scalar Bar)
scalar_bar = vtkScalarBarActor()
scalar_bar.SetNumberOfLabels(5)
scalar_bar.SetVerticalTitleSeparation(15)

# Add it to the renderer but keep it hidden initially
renderer.AddActor(scalar_bar)
scalar_bar.SetVisibility(False)
# Set the size of the bar as a fraction of the viewport
scalar_bar.SetWidth(0.1)  # 10% of the viewport width
scalar_bar.SetHeight(0.5) # 50% of the viewport height

# --- Trame Setup ---
server = get_server(client_type="vue2"); state, ctrl = server.state, server.controller
# !!!!!
server_event_loop = asyncio.get_event_loop()

# --- THIS IS THE KEY CHANGE ---
# Set the base_url directly on the server's settings object.
# This ensures the server knows its path before it even starts.
server.client_base_url = "/trame"
# ----------------------------

state.trame__title = "Fracture and Time-Series Viewer"

server.cli.add_argument("--pvd_file"); 
server.cli.add_argument("--wellbore_file"); 
server.cli.add_argument("--prod_file")

for key in ["timeseries", "prod", "wellbore"]:
    # state.setdefault(f"{key}_visibility", True)
    state.setdefault("timeseries_visibility", True)
    state.setdefault("prod_visibility", False)
    state.setdefault("wellbore_visibility", True)
    state.setdefault(f"{key}_representation", Representation.Surface)
    state.setdefault(f"{key}_opacity", 1.0 if key != "wellbore" else 0.7)
    if key != "wellbore":
        state.setdefault(f"{key}_color_array_idx", 0); state.setdefault(f"{key}_color_preset", LookupTable.Rainbow)
        state.setdefault(f"{key}_array_list", [])
state.setdefault("time_values", []); state.setdefault("file_paths", []); state.setdefault("current_time_idx", 0); state.setdefault("max_time_idx", -1)
state.setdefault("cube_axes_visibility", True); state.setdefault("background_is_white", True); state.setdefault("legend_visibility", False)

state.setdefault("app_title", "HYFRACT Viewer")
state.setdefault("prod_visibility", True)
state.setdefault("prod_representation", Representation.Surface)
state.setdefault("prod_color_array_idx", 0)
state.setdefault("prod_color_preset", LookupTable.Rainbow)
state.setdefault("prod_opacity", 1.0)
state.setdefault("prod_array_list", [])
state.setdefault("wellbore_visibility", True)
state.setdefault("wellbore_representation", Representation.Surface)
state.setdefault("wellbore_opacity", 0.7)


def get_simulation_state(process_name: str) -> tuple[str, list[int]]:
    """
    Checks the state of processes with a given name.
    Returns a status string ("running", "zombie", "not_running") and a list of PIDs.
    """
    try:
        # Use ps to get the PID and STAT column for all processes named process_name
        # -C flag selects by command name. -o specifies output columns.
        cmd = ['ps', '-o', 'pid,stat', '-C', process_name]
        result = subprocess.run(cmd, capture_output=True, text=True)

        if result.returncode != 0:
            return "not_running", []

        lines = result.stdout.strip().split('\n')[1:] # Skip header
        pids = []
        is_running_active = False
        for line in lines:
            parts = line.strip().split()
            pid = int(parts[0])
            stat = parts[1]
            pids.append(pid)
            if not stat.startswith('Z'):
                is_running_active = True
        
        if is_running_active:
            return "running", pids
        else:
            return "zombie", pids

    except FileNotFoundError:
        logger.error("The 'ps' or 'pgrep' command was not found.")
        return "not_running", []


def apply_colormap(mapper, preset):
    """Applies a specific color preset to a VTK mapper's lookup table."""
    lut = mapper.GetLookupTable()

    # The vtkColorTransferFunction is needed for custom gradients
    if preset in [LookupTable.Viridis, LookupTable.Coolwarm]:
        ctf = vtkColorTransferFunction()
        ctf.SetColorSpaceToDiverging() # Use a perceptually-friendly space

        if preset == LookupTable.Viridis:
            # Viridis (Purple -> Blue -> Green -> Yellow)
            ctf.AddRGBPoint(0.0, 0.267, 0.005, 0.329) # Purple
            ctf.AddRGBPoint(0.25, 0.254, 0.288, 0.555) # Blue
            ctf.AddRGBPoint(0.5, 0.122, 0.554, 0.556) # Green
            ctf.AddRGBPoint(0.75, 0.526, 0.776, 0.352) # Light Green
            ctf.AddRGBPoint(1.0, 0.993, 0.906, 0.144) # Yellow

        elif preset == LookupTable.Coolwarm:
            # Coolwarm (Blue -> White -> Red)
            ctf.AddRGBPoint(0.0, 0.2298, 0.2987, 0.7536) # Blue
            ctf.AddRGBPoint(0.5, 0.865, 0.865, 0.865)   # White
            ctf.AddRGBPoint(1.0, 0.706, 0.016, 0.150)   # Red
        
        # Tell the mapper to use this custom color transfer function
        mapper.SetLookupTable(ctf)
        lut = ctf # Ensure the scalar bar also uses it
    
    # Keep the original logic for the simpler presets
    elif preset == LookupTable.Rainbow:
        lut.SetHueRange(0.666, 0.0)
        # ... (rest of rainbow logic)
    # ... (rest of elif statements for other presets)
    
    # This is important for all types
    lut.Build()

# --- Core Functions (No changes from previous version) ---
def parse_pvd_file(pvd_file_path):
    timesteps, file_paths = [], []
    if not pvd_file_path or not os.path.exists(pvd_file_path): return timesteps, file_paths
    pvd_directory = os.path.dirname(pvd_file_path)
    try:
        tree = ET.parse(pvd_file_path)
        root = tree.getroot()
        for dataset in root.findall(".//DataSet"):
            timesteps.append(float(dataset.get("timestep")))
            file_paths.append(os.path.join(pvd_directory, dataset.get("file")))
    except Exception as e: logger.error(f"Error parsing PVD file: {e}")
    return timesteps, file_paths

def extract_data_arrays(reader_output):
    arrays, idx = [], 0
    if not reader_output: return arrays
    for field, assoc in [(reader_output.GetPointData(), vtkDataObject.FIELD_ASSOCIATION_POINTS), (reader_output.GetCellData(), vtkDataObject.FIELD_ASSOCIATION_CELLS)]:
        if field:
            for i in range(field.GetNumberOfArrays()):
                arr = field.GetArray(i)
                if arr and arr.GetName():
                    arrays.append({"text": arr.GetName(), "value": idx, "range": list(arr.GetRange()), "type": assoc}); idx += 1
    return arrays



# def apply_initial_camera_view(**kwargs):
#     camera = renderer.GetActiveCamera()
#     # Determine scene bounds for precise camera positioning
#     scene_bbox = vtkBoundingBox()
#     if cracks_file_loaded_g and cracks_actor.GetVisibility() and cracks_reader.GetOutput() and cracks_reader.GetOutput().GetNumberOfPoints() > 0:
#         scene_bbox.AddBounds(cracks_actor.GetBounds())
#     if wellbore_file_loaded_g and wellbore_actor.GetVisibility() and wellbore_reader.GetOutput() and wellbore_reader.GetOutput().GetNumberOfPoints() > 0:
#         scene_bbox.AddBounds(wellbore_actor.GetBounds())

#     scene_bounds_arr = [-1.0, 1.0, -1.0, 1.0, -1.0, 1.0] # Default if no valid actor bounds
#     if scene_bbox.IsValid():
#         scene_bbox.GetBounds(scene_bounds_arr)
#         print(f"  Calculated scene bounds for explicit camera positioning: {scene_bounds_arr}")
#     else:
#         print(f"  No valid actor bounds for explicit camera positioning, using default: {scene_bounds_arr}")

#     center_x = (scene_bounds_arr[0] + scene_bounds_arr[1]) / 2.0
#     center_y = (scene_bounds_arr[2] + scene_bounds_arr[3]) / 2.0
#     center_z = (scene_bounds_arr[4] + scene_bounds_arr[5]) / 2.0
    
#     # Set Focal Point first
#     camera.SetFocalPoint(center_x, center_y, center_z)

#     length_x = scene_bounds_arr[1] - scene_bounds_arr[0]
#     length_y = scene_bounds_arr[3] - scene_bounds_arr[2]
#     length_z = scene_bounds_arr[5] - scene_bounds_arr[4]
#     epsilon = 1e-6
#     max_length = max(length_x, length_y, length_z, epsilon)

#     view_angle_rad = camera.GetViewAngle() * (math.pi / 180.0)
#     distance = max_length # Fallback distance
#     if math.tan(view_angle_rad / 2.0) > epsilon: # Avoid division by zero or tiny numbers
#             distance = (max_length / 2.0) / math.tan(view_angle_rad / 2.0)
#     distance *= 2.0 # Zoom out a bit more, factor to ensure everything is comfortably in view

#     # MODIFIED: Set camera position for a view looking ALONG +Y world axis (camera at -Y side)
#     camera.SetPosition(center_x - distance/3.0, center_y - distance, center_z)

#     # MODIFIED: For a view looking ALONG +Y world axis (camera at -Y, looking toward origin),
#     # set world +Z as "up" in the image. This makes world +X point to the right.
#     camera.SetViewUp(0, 1, 0)






def apply_custom_camera_view(**kwargs):
    bbox = vtkBoundingBox()

    camera = renderer.GetActiveCamera()
    camera.SetFocalPoint(0, 0, 0)
    camera.SetPosition(0, -20, 0) 
    camera.SetViewUp(0, 1 , 0)   
    camera.SetViewAngle(145)    

    actors_map = {"timeseries": (state.timeseries_visibility, timeseries_actor), "wellbore": (state.wellbore_visibility, wellbore_actor), "prod": (state.prod_visibility, prod_actor)}
    for key, (visible, actor) in actors_map.items():
        if visible and actor.GetMapper() and actor.GetMapper().GetInput():
            bbox.AddBounds(actor.GetBounds())
    if bbox.IsValid():
        bounds = [0.0] * 6; bbox.GetBounds(bounds)
        renderer.ResetCamera(bounds); cube_axes.SetBounds(bounds)
    else:
        renderer.ResetCamera(); cube_axes.SetBounds(-1, 1, -1, 1, -1, 1)
    cube_axes.SetCamera(renderer.GetActiveCamera())
    if kwargs.get("trigger_update", False): ctrl.view_update()





def update_actor_representation(actor, mode):
    prop = actor.GetProperty()
    prop.SetRepresentationToPoints() if mode == Representation.Points else prop.SetRepresentationToWireframe() if mode == Representation.Wireframe else prop.SetRepresentationToSurface()
    prop.SetPointSize(5 if mode == Representation.Points else 1)
    prop.EdgeVisibilityOff() if mode != Representation.SurfaceWithEdges else prop.EdgeVisibilityOn()

class PVDFileHandler(FileSystemEventHandler):
    def on_any_event(self, event):
        global _reload_timer
        if not event.is_directory and event.src_path == state.pvd_file_path:
            logger.info(f"FS event '{event.event_type}' for {event.src_path}, reloading.")
            # # !!!
            # # asyncio.run_coroutine_threadsafe(lambda **kwargs: reload_data_and_notify(kwargs), server.loop)
            # server_event_loop.call_soon_threadsafe(lambda **kwargs: reload_data_and_notify(kwargs))

            # Cancel any scheduled reload
            if _reload_timer:
                _reload_timer.cancel()

            # Schedule a new reload after 0.5 seconds
            _reload_timer = Timer(3.0, lambda: server_event_loop.call_soon_threadsafe(lambda **kwargs: reload_data_and_notify(kwargs)))
            _reload_timer.start()


def reload_data_and_notify(kwargs):
    #await asyncio.sleep(0.5)

    load()

    #await state.flush("time_values", "file_paths", "max_time_idx")
    ctrl.view_update()
    print("===reload_data_and_notify===")


def load_pvd_data():
    timesteps, file_paths = parse_pvd_file(state.pvd_file_path)
    state.time_values, state.file_paths = timesteps, file_paths
    state.max_time_idx = len(timesteps) - 1
    # if file_paths: on_time_change(min(state.current_time_idx, state.max_time_idx), recenter_camera=True)
    if file_paths: on_time_change(min(state.current_time_idx, state.max_time_idx), recenter_camera=False)


@state.change("current_time_idx")
def on_time_change(current_time_idx, **kwargs):
    idx = int(current_time_idx)
    if not (0 <= idx < len(state.file_paths)): return
    timeseries_reader.SetFileName(state.file_paths[idx]); timeseries_reader.Update()
    state.timeseries_array_list = extract_data_arrays(timeseries_reader.GetOutput())
    if kwargs.get("recenter_camera", False): apply_custom_camera_view(trigger_update=True)
    else: ctrl.view_update()


@state.change("timeseries_opacity", "wellbore_opacity", "prod_opacity")
def update_all_opacities(**kwargs):
    timeseries_actor.GetProperty().SetOpacity(state.timeseries_opacity); wellbore_actor.GetProperty().SetOpacity(state.wellbore_opacity); prod_actor.GetProperty().SetOpacity(state.prod_opacity)
    ctrl.view_update()

@state.change("timeseries_visibility", "wellbore_visibility", "cube_axes_visibility","prod_visibility")
def update_visibility(**kwargs):
    timeseries_actor.SetVisibility(state.timeseries_visibility); wellbore_actor.SetVisibility(state.wellbore_visibility); cube_axes.SetVisibility(state.cube_axes_visibility); prod_actor.SetVisibility(state.prod_visibility)
    apply_custom_camera_view(trigger_update=True)


@state.change("background_is_white")
def update_background(background_is_white, **kwargs):
    renderer.SetBackground(1.0, 1.0, 1.0) if background_is_white else renderer.SetBackground(0.0, 0.0, 0.0)
    ctrl.view_update()


@state.change("wellbore_representation")
def update_wellbore_representation(wellbore_representation, **kwargs):
    update_actor_representation(wellbore_actor, wellbore_representation)
    if hasattr(ctrl, 'view_update'): ctrl.view_update()

@state.change("prod_representation")
def update_prod_representation(prod_representation, **kwargs):
    update_actor_representation(prod_actor, prod_representation)
    if hasattr(ctrl, 'view_update'): ctrl.view_update()

@state.change("timeseries_representation")
def update_timeseries_representation(timeseries_representation, **kwargs):
    update_actor_representation(timeseries_actor, timeseries_representation)
    if hasattr(ctrl, 'view_update'): ctrl.view_update()

@state.change("legend_visibility")
def update_legend_visibility(legend_visibility, **kwargs):
    scalar_bar.SetVisibility(legend_visibility)

    # # If the legend is now visible, we must update it
    # if legend_visibility:
    #     # Check if there is data to color by
    #     if state.prod_array_list:
    #         logger.info("Legend visible, refreshing production data color range.")
    #         # Re-apply the coloring for the 'prod' dataset. This will
    #         # update the mapper's scalar range and then update the legend
    #         # to match that mapper.
    #         update_prod_coloring(prod_color_array_idx=state.prod_color_array_idx)
    #     else:
    #         logger.warning("Tried to show legend, but no production data is available to color.")

    # # !!!!
    # update_coloring(prod_color_array_idx=state.prod_color_array_idx)
    # apply_colormap(prod_mapper, state.prod_color_preset)
    # # !!!!!

    ctrl.view_update()

# @state.change("timeseries_color_preset")
# def update_timeseries_color_preset(timeseries_color_preset, **kwargs):
#     use_lut_preset(timeseriescracks_mapper, timeseries_color_preset)
#     if hasattr(ctrl, 'view_update'): ctrl.view_update()

# @state.change("timeseries_color_array_idx", "prod_color_array_idx")
# def update_color_by_array(**kwargs):
#     """
#     This function is called when the 'Scalar Field' or 'Colormap' dropdown changes.
#     It configures the mapper to use the selected data array for coloring.
#     """
#     # Determine which object was changed (timeseries or prod)
#     if "timeseries_color_array_idx" in kwargs:
#         key = "timeseries"
#         mapper = timeseries_mapper
#         new_idx = int(kwargs["timeseries_color_array_idx"])
#     elif "prod_color_array_idx" in kwargs:
#         key = "prod"
#         mapper = prod_mapper
#         new_idx = int(kwargs["prod_color_array_idx"])
#     else:
#         # This function was triggered by a colormap change, do nothing here.
#         return
        
#     array_list = state[f"{key}_array_list"]
#     if not (0 <= new_idx < len(array_list)):
#         # If the index is invalid, turn off scalar coloring
#         mapper.SetScalarVisibility(False)
#         logger.warning(f"Invalid color array index for {key}, disabling scalar coloring.")
#         ctrl.view_update()
#         return

#     # Get the details of the selected array (name, range, type)
#     selected_array = array_list[new_idx]
#     array_name = selected_array["text"]
#     array_range = selected_array["range"]
#     array_type = selected_array["type"]

#     # --- This is the crucial part that "flips the switch" ---
#     mapper.SetScalarVisibility(True)  # 1. Turn on scalar coloring
#     mapper.SelectColorArray(array_name) # 2. Tell it which array to use

#     # 3. Tell it whether the data is on points or cells
#     if array_type == vtkDataObject.FIELD_ASSOCIATION_POINTS:
#         mapper.SetScalarModeToUsePointFieldData()
#     else:
#         mapper.SetScalarModeToUseCellFieldData()
    
#     # 4. Set the color range to match the data range
#     mapper.SetScalarRange(array_range[0], array_range[1])

#     # Also apply the currently selected colormap for this object
#     apply_colormap(mapper, state[f"{key}_color_preset"])

#     # --- LEGEND CONFIGURATION ---
#     # 1. Link the legend to the correct lookup table (colormap)
#     scalar_bar.SetLookupTable(mapper.GetLookupTable())
#     # 2. Set the legend's title to the name of the active scalar field
#     scalar_bar.SetTitle(array_name)
#     # 3. Make the legend visible (respecting the UI checkbox)
#     scalar_bar.SetVisibility(state.legend_visibility)

#     logger.info(f"Updated {key} to color by '{array_name}'.")
#     ctrl.view_update()





# @state.change(
#     "timeseries_color_array_idx", "prod_color_array_idx"
# )
# def update_coloring(**kwargs):
#     """
#     This function is called when the 'Scalar Field' or 'Colormap' for either
#     timeseries or prod data is changed. It configures the correct mapper and
#     ensures the legend (scalar bar) is updated to match.
#     """
#     # --- DIAGNOSTIC ---
#     logger.info(f"Coloring function triggered by: {list(kwargs.keys())}")

#     key = None
#     if any(k.startswith("timeseries_") for k in kwargs):
#         key = "timeseries"
#         mapper = timeseries_mapper
#     elif any(k.startswith("prod_") for k in kwargs):
#         key = "prod"
#         mapper = prod_mapper
#     else:
#         return

#     array_list = state[f"{key}_array_list"]
#     color_idx = int(state[f"{key}_color_array_idx"])
    
#     print("==============================================")
#     print(list(kwargs.keys()))
#     print(array_list)
#     print(color_idx)
#     print("==============================================")

#     if not array_list:
#         logger.warning(f"Attempted to update color for '{key}', but its array list is empty.")
#         return

#     if not (0 <= color_idx < len(array_list)):
#         logger.warning(f"Invalid color index for '{key}'. Disabling scalar visibility.")
#         mapper.SetScalarVisibility(False)
#         scalar_bar.SetVisibility(False)
#         ctrl.view_update()
#         return

#     mapper.SetScalarVisibility(True)
#     selected_array = array_list[color_idx]
#     array_name = selected_array["text"]
#     array_range = selected_array["range"]
#     array_type = selected_array["type"]

#     # --- DIAGNOSTIC ---
#     logger.info(f"Updating '{key}' to color by '{array_name}'...")

#     mapper.SelectColorArray(array_name)
#     if array_type == vtkDataObject.FIELD_ASSOCIATION_POINTS:
#         mapper.SetScalarModeToUsePointFieldData()
#     else:
#         mapper.SetScalarModeToUseCellFieldData()
#     mapper.SetScalarRange(array_range[0], array_range[1])

#     color_preset = state[f"{key}_color_preset"]
#     apply_colormap(mapper, color_preset)

#     # This is the critical part for the legend
#     scalar_bar.SetLookupTable(mapper.GetLookupTable())
#     scalar_bar.SetTitle(array_name)
#     scalar_bar.SetVisibility(state.legend_visibility)

#     logger.info(f"Successfully updated '{key}' visualization and legend.")
#     ctrl.view_update()


@state.change("timeseries_color_array_idx")
def update_timeseries_coloring(timeseries_color_array_idx, **kwargs):
    logger.info("--- TIMESERIES COLORING CALLED ---")
    key = "timeseries"
    mapper = timeseries_mapper
    array_list = state.timeseries_array_list
    color_idx = int(timeseries_color_array_idx)

    if not (0 <= color_idx < len(array_list)):
        logger.warning(f"Invalid color index for {key}. Disabling scalar visibility.")
        mapper.SetScalarVisibility(False)
        ctrl.view_update() # Make sure to update the view
        return

    selected_array = array_list[color_idx]
    array_name = selected_array["text"]
    logger.info(f"Updating '{key}' to color by '{array_name}'...")
    
    mapper.SetScalarVisibility(True)
    mapper.SelectColorArray(array_name)

    # --- THIS IS THE CORRECTED LINE ---
    if selected_array["type"] == vtkDataObject.FIELD_ASSOCIATION_POINTS:
        mapper.SetScalarModeToUsePointFieldData()
    else:
        mapper.SetScalarModeToUseCellFieldData()
    
    mapper.SetScalarRange(selected_array["range"][0], selected_array["range"][1])
    
    apply_colormap(mapper, state.timeseries_color_preset)

    # This is the critical part for the legend
    scalar_bar.SetLookupTable(mapper.GetLookupTable())
    scalar_bar.SetTitle(array_name)
    scalar_bar.SetVisibility(state.legend_visibility)
    ctrl.view_update()


@state.change("prod_color_array_idx")
def update_prod_coloring(prod_color_array_idx, **kwargs):
    logger.info("--- PROD COLORING CALLED ---")
    key = "prod"
    mapper = prod_mapper
    array_list = state.prod_array_list
    color_idx = int(prod_color_array_idx)

    if not (0 <= color_idx < len(array_list)):
        logger.warning(f"Invalid color index for {key}. Disabling scalar visibility.")
        mapper.SetScalarVisibility(False)
        return

    selected_array = array_list[color_idx]
    array_name = selected_array["text"]
    logger.info(f"Updating '{key}' to color by '{array_name}'...")

    mapper.SetScalarVisibility(True)
    mapper.SelectColorArray(array_name)
    mapper.SetScalarModeToUsePointData() if selected_array["type"] == vtkDataObject.FIELD_ASSOCIATION_POINTS else mapper.SetScalarModeToUseCellData()
    mapper.SetScalarRange(selected_array["range"][0], selected_array["range"][1])

    apply_colormap(mapper, state.prod_color_preset)

    # This is the critical part for the legend
    scalar_bar.SetLookupTable(mapper.GetLookupTable())
    scalar_bar.SetTitle(array_name)
    scalar_bar.SetVisibility(state.legend_visibility)
    ctrl.view_update()



# --- UI Layout Definition ---
with SinglePageWithDrawerLayout(server) as layout:
    layout.title.set_text("Result Visualization")

    with layout.toolbar:
        with vuetify.VRow(classes="flex-grow-1 align-right", dense=True):
            # with vuetify.VCol(cols="auto", classes="pa-1"): vuetify.VChip("{{ 0 }}", outlined=True, small=True, classes="ml-2")
            with vuetify.VCol(classes="ml-2"): vuetify.VSlider(label="Time Step", v_model="current_time_idx", min=0, max=("max_time_idx", 0), step=1, thumb_label=True, hide_details=True, dense=True)
            # with vuetify.VCol(cols="auto", classes="pa-1"): vuetify.VChip("{{ time_values.length > 0 ? time_values[time_values.length - 1].toFixed(3) : '0.0' }}", outlined=True, small=True, classes="mr-2")
        vuetify.VSpacer()
        with vuetify.VCol(cols="auto"):
             with vuetify.VBtn(icon=True, click=lambda **kwargs: apply_custom_camera_view(trigger_update=True)):
                vuetify.VIcon("mdi-crop-free")
        
        with vuetify.VCol(cols="auto"):
            vuetify.VCheckbox(
                v_model="cube_axes_visibility",
                on_icon="mdi-cube-outline",
                off_icon="mdi-cube-off-outline",
                dense=True,
                hide_details=True,
            )

        with vuetify.VCol(cols="auto"):
            vuetify.VCheckbox(
                v_model="background_is_white",
                on_icon="mdi-white-balance-sunny",
                off_icon="mdi-weather-night",
                dense=True,
                hide_details=True,
            )

        # --- ADD THIS CHECKBOX FOR THE LEGEND ---
        vuetify.VCheckbox(
            v_model="legend_visibility",
            on_icon="mdi-format-list-bulleted-square",
            off_icon="mdi-format-list-bulleted-type",
            dense=True,
            hide_details=True,
        )


    with layout.drawer as drawer:
        drawer.width = 210
        # In your "with layout.drawer as drawer:" block
        colormap_items = [
            {"text": "Rainbow (Avoid)", "value": LookupTable.Rainbow}, # Renamed to discourage use
            {"text": "Viridis (Sequential)", "value": LookupTable.Viridis},
            {"text": "Coolwarm (Diverging)", "value": LookupTable.Coolwarm},
            {"text": "Greyscale", "value": LookupTable.Greyscale},
            {"text": "Inv Greyscale", "value": LookupTable.Inverted_Greyscale},
            {"text": "Inv Rainbow", "value": LookupTable.Inverted_Rainbow}
        ]

        for key, name in [("timeseries", "Time Series"), ("wellbore", "Wellbore"), ("prod", "Production")]:
            with vuetify.VCard(classes="mb-4"):
                vuetify.VCardTitle(f"{name} Controls", classes="grey lighten-2 py-1 text-subtitle-1")
                with vuetify.VCardText(classes="pa-2"):
                    vuetify.VCheckbox(v_model=f"{key}_visibility", label="Visible", dense=True, hide_details=True)
                    vuetify.VSelect(v_model=f"{key}_representation", items=(f"representations_{key}_list", [{"text": "Points", "value": Representation.Points}, {"text": "Wireframe", "value": Representation.Wireframe}, {"text": "Surface", "value": Representation.Surface}, {"text": "Surface with Edges", "value": Representation.SurfaceWithEdges}]), label="Representation", hide_details=True, dense=True, outlined=True, classes="pt-2")
                    # if key == "timeseries":
                    if key in ["timeseries","prod"]:
                        vuetify.VSelect(
                            v_model=f"{key}_color_array_idx",
                            items=(f"{key}_array_list", []),
                            label="Scalar Field",
                            dense=True, hide_details=True, outlined=True, classes="pt-2"
                        )
                        # vuetify.VSelect(
                        #     v_model=f"{key}_color_preset",
                        #     # Use the full colormap_items list here
                        #     items=("colormap_items", colormap_items),
                        #     label="Colormap",
                        #     dense=True, hide_details=True, outlined=True, classes="pt-2"
                        # )
                        
                    vuetify.VSlider(v_model=f"{key}_opacity", min=0, max=1, step=0.01, label="Opacity", dense=True, hide_details=True, classes="pt-2")

    with layout.content:
        with vuetify.VContainer(fluid=True, classes="pa-0 fill-height"):
            view = vtk.VtkRemoteLocalView(renderWindow, namespace="view")
            ctrl.view_update = view.update
            ctrl.on_server_ready.add(view.update)


def load():
    args = server.cli.parse_args()
    state.pvd_file_path = args.pvd_file
    if args.wellbore_file and os.path.exists(args.wellbore_file): 
        # wellbore_reader.SetFileName(args.wellbore_file)
        # wellbore_reader.Update()

        print(args.wellbore_file)
        file_path_wellbore = args.wellbore_file

        wellbore_reader = vtkXMLUnstructuredGridReader()
        wellbore_mapper.SetInputConnection(wellbore_reader.GetOutputPort())
        wellbore_reader.SetFileName(file_path_wellbore); 
        wellbore_reader.Update()
        state.wellbore_file_path = file_path_wellbore
        state.initial_wellbore_array_list = extract_data_arrays(wellbore_reader.GetOutput())


    else: 
        state.wellbore_visibility = False; 
        logger.warning(f"Wellbore file not found: {args.wellbore_file}")

    if args.prod_file and os.path.exists(args.prod_file):
        print(args.prod_file)
        file_path_prod = args.prod_file
        
        prod_reader = vtkXMLUnstructuredGridReader()
        prod_mapper.SetInputConnection(prod_reader.GetOutputPort())
        prod_reader.SetFileName(file_path_prod); 
        prod_reader.Update()
        state.prod_file_path = file_path_prod
        state.prod_array_list = extract_data_arrays(prod_reader.GetOutput())
    else: 
        state.prod_visibility = False; 
        logger.info(f"Production simulation running.")
        logger.warning(f"Production results file not found: {args.prod_file}")

        
    load_pvd_data()

    # apply_colormap(prod_mapper, state.prod_color_preset)




def main():
    args = server.cli.parse_args()
    load()
    if state.pvd_file_path and os.path.exists(os.path.dirname(state.pvd_file_path)):
        observer = Observer(); observer.schedule(PVDFileHandler(), os.path.dirname(state.pvd_file_path), recursive=False)
        observer.start(); logger.info(f"Watching {os.path.dirname(state.pvd_file_path)} for changes..."); 
        server.controller.on_server_shutting_down.add(observer.join)



    ctrl.on_server_ready.add(lambda **kwargs: apply_custom_camera_view(trigger_update=True))
    


    # The server will now automatically use the base_url from its settings
    # logger.info(f"Starting Trame server on port {args.port} with base_url '{base_url}'")

    # # When the server is ready, initialize the coloring and reset the camera
    # @ctrl.on_server_ready.add
    # def on_ready(**kwargs):
    #     update_coloring(timeseries_color_array_idx=state.timeseries_color_array_idx)
    #     if state.prod_array_list:
    #          update_coloring(prod_color_array_idx=state.prod_color_array_idx)
    #     apply_custom_camera_view(trigger_update=True)


    # # When the server is ready, initialize the coloring for each dataset
    # @ctrl.on_server_ready.add
    # def on_ready(**kwargs):
    #     if state.timeseries_array_list:
    #         update_timeseries_coloring(state.timeseries_color_array_idx)
    #     if state.prod_array_list:
    #         # When initializing, we want the Production coloring to be the one
    #         # that controls the legend last, so we call it after timeseries.
    #         update_prod_coloring(state.prod_color_array_idx)
    #     apply_custom_camera_view(trigger_update=True)



    ctrl.on_client_connected.add(lambda **kwargs: reload_data_and_notify(kwargs))

    # # apply_colormap(timeseries_mapper, state.timeseries_color_preset)
    # apply_colormap(prod_mapper, state.prod_color_preset)
    # update_coloring(prod_color_array_idx=state.prod_color_array_idx)
    

    server.start(port=args.port,open_browser=False)

if __name__ == "__main__":
    main()
