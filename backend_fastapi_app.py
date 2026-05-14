from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from typing import Optional, Dict, Any, List
import subprocess
import os
import logging
import sys
import socket
import time
import signal
import httpx
import asyncio

# !!!!!!!!!!
import glob
import re

# Add signal to your imports at the top of the file
import signal
from fastapi import APIRouter

from pathlib import Path

# Configure basic logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Initialize the FastAPI application
app = FastAPI()

# --- Configuration ---
SIMULATION_INPUT_FILES_DIR = "/home/hyfract_user/hyfract_webapp/simulation_inputs"
INPUTDATA_GENERATOR_DIR = SIMULATION_INPUT_FILES_DIR
INPUTDATA_GENERATOR_EXECUTABLE_NAME = "inputdatagenerator"
os.makedirs(SIMULATION_INPUT_FILES_DIR, exist_ok=True)

TRAME_HF_SCRIPT_PATH = "/home/hyfract_user/hyfract_webapp/trame_visualization_HF.py"
PVPYTHON_EXECUTABLE="/home/hyfract_user/hyfract_webapp/ParaView-5.13.3-MPI-Linux-Python3.10-x86_64/bin/pvpython"
XVFB_OPTION1 = "xvfb-run"
XVFB_OPTION2 = "-a"
pvd_filename = "simulation_output_timeseries.pvd"
CRACKS_VTK_FILENAME = "initial_cracks.vtu"
WELLBORE_VTK_FILENAME = "wellbore_and_lateral.vtu"

TRAME_PORT_INT = 8080
TRAME_PORT_STR = str(TRAME_PORT_INT)
HOST_PATH = "127.0.0.1" # Bind internal services to localhost for security
TRAME_RESULTS_URL = f"http://{HOST_PATH}:{TRAME_PORT_INT}"

SIMULATION_OUTPUT_FILE = "/home/hyfract_user/hyfract_webapp/simulation_inputs/wellbore_pressure.out"
# SIMULATION_OUTPUT_FILE = "/home/hyfract_user/hyfract_webapp/simulation_inputs/simulation_output_t00012.vtu"

# --- Configuration ---
VTK_GENERATOR_DIR = "/home/hyfract_user/hyfract_webapp/static"
VTK_GENERATOR_EXECUTABLE_NAME = "generate_vtk"

INPUTDATA_GENERATOR_DIR = "/home/hyfract_user/hyfract_webapp/simulation_inputs/"
INPUTDATA_GENERATOR_EXECUTABLE_NAME = "inputdatagenerator"
INPUTDATA_DAT_DIR = "/home/hyfract_user/hyfract_webapp/simulation_inputs"


# --- Pydantic Models ---
class FracturingRequestPayload(BaseModel):
    simulation_type: str
    num_cracks: int
    crack_interval: float
    solid_type: str
    material_constants: str
    fracture_toughness: float
    fluid_type: str
    injection_strength: float
    leakoff_type: str
    leakoff_constants: str
    total_steps: int
    newtonian_viscosity: Optional[float] = None
    power_law_consistency: Optional[float] = None
    power_law_index: Optional[float] = None


# !!!!!!!!!!!!!!!!
class ProductionRequestPayload(BaseModel):
    simulation_type: str
    medium_permeability: float
    oil_viscosity: float
    drawout_pressure: float
    num_cracks: int






class WellboreData(BaseModel):
    time: List[float]
    width1: List[float]
    width2: List[float]

# --- Global variable to hold the Trame process ---
trame_results_process_handler: Optional[subprocess.Popen] = None

# --- THIS IS THE MISSING FUNCTION ---
def read_total_steps_from_config() -> int:
    """Reads the 'total_steps' value from the config.dat file."""
    try:
        config_path = os.path.join(INPUTDATA_GENERATOR_DIR, "config.dat")
        if not os.path.exists(config_path):
            return 100
        with open(config_path, 'r') as f:
            for line in f:
                if 'total_steps' in line:
                    return int(line.split('=')[1].strip())
    except Exception as e:
        logger.warning(f"Could not read total_steps from config, using default. Error: {e}")
        return 100
    return 100
    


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




def kill_processes(pids: list[int]):
    """Forcibly kills a list of processes by their PIDs."""
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
            logger.info(f"Killed zombie process with PID: {pid}")
        except ProcessLookupError:
            logger.warning(f"Process with PID {pid} not found, likely already gone.")
        except Exception as e:
            logger.error(f"Failed to kill process {pid}: {e}")


# --- API Endpoints ---
@app.get("/")
async def home():
    return {"message": "FastAPI backend for HYFRACT is running!"}



# ------------------- ADD THIS NEW ENDPOINT -------------------
@app.get("/api/simulation-progress")
async def get_simulation_progress():
    """
    Scans the simulation directory to find the latest timestep file
    and returns the current progress.
    """
    # IMPORTANT: Ensure this path matches where your .vtu files are created.
    simulation_dir = "/home/hyfract_user/hyfract_webapp/simulation_inputs/"
    
    # Use glob to find all files matching the pattern
    # This is more efficient than listing the whole directory
    files = glob.glob(os.path.join(simulation_dir, "simulation_output_t*.vtu"))

    if not files:
        # If no output files exist yet, progress is 0
        return {"current_step": 0}

    max_step = 0
    # Regular expression to extract the number from "simulation_output_t00001.vtu"
    pattern = re.compile(r"simulation_output_t(\d+)\.vtu")

    for f in files:
        match = pattern.search(os.path.basename(f))
        if match:
            # Found a file, extract the step number
            step = int(match.group(1))
            if step > max_step:
                max_step = step
    
    return {"current_step": max_step}
# -------------------------------------------------------------



# @app.post("/api/run-fracturing-simulation")
# async def handle_run_fracturing_simulation(payload: FracturingRequestPayload):
#     logger.info(f"Received POST to /api/run-fracturing-simulation")
#     try:
#         dat_filepath = os.path.join(INPUTDATA_GENERATOR_DIR, "config.dat")
#         with open(dat_filepath, 'w') as f:
#             for key, value in payload.dict().items():
#                 if value is not None:
#                     f.write(f"{key} = {value}\n")
        
#         # This part should be replaced with your actual simulation logic
#         # For now, we simulate success.
#         logger.info(f"Input data generation successful.")
#         return {"message": "Input data generation successful. Ready to run main simulation."}

#     except Exception as e:
#         logger.error(f"Error in /api/run-fracturing-simulation: {e}", exc_info=True)
#         raise HTTPException(status_code=500, detail=f"An unexpected error occurred: {e}")

@app.post("/api/run-fracturing-simulation-prep")
async def handle_run_fracturing_simulation(payload: FracturingRequestPayload):
    logger.info(f"Received POST to /api/run-fracturing-simulation with payload: {payload.dict()}")
    
    # List of simulation processes to check
    sim_processes_to_check = ["FUN1", "FUN2"]
    all_zombie_pids = []

    # 1. Loop through each process name to check its state
    for process_name in sim_processes_to_check:
        status, pids = get_simulation_state(process_name)

        if status == "running":
            logger.warning(f"Request rejected: An active simulation is already running with PID(s): {pids}.")
            # Use HTTPException with 409 Conflict to send a specific error to the frontend
            raise HTTPException(
                status_code=409,  # 409 Conflict
                detail=f"A simulation is already running. Please wait for it to complete."
            )
        
        elif status == "zombie":    
            logger.info(f"Found zombie processes with PIDs: {pids}.")
            all_zombie_pids.extend(pids)

    # 2. After checking all processes, clean up any zombies that were found
    if all_zombie_pids:
        # Use set to ensure we don't try to kill the same PID twice if it's somehow duplicated
        unique_zombie_pids = list(set(all_zombie_pids))
        logger.warning(f"Cleaning up zombie simulation processes with PIDs: {unique_zombie_pids}.")
        kill_processes(unique_zombie_pids)
        # Allow execution to continue after cleanup
    

    try:
        # --- 1. Write the configuration from the payload ---
        dat_filename = "config.dat"
        dat_filepath = os.path.join(INPUTDATA_GENERATOR_DIR, dat_filename)

        logger.info(f"Writing parameters to: {dat_filepath}")
        with open(dat_filepath, 'w') as f:
            for key, value in payload.dict().items():
                if value is not None:
                    f.write(f"{key} = {value}\n")
        logger.info(f"Successfully wrote parameters to {dat_filepath}")

        # --- 2. Run the external input data generator executable ---
        process = subprocess.run("rm /home/hyfract_user/hyfract_webapp/simulation_inputs/initial_cracks.vtu",shell=True)
        process = subprocess.run("rm /home/hyfract_user/hyfract_webapp/simulation_inputs/wellbore_and_lateral.vtu",shell=True)
        process = subprocess.run("rm /home/hyfract_user/hyfract_webapp/simulation_inputs/simulation_output_*",shell=True)
        process = subprocess.run("rm /home/hyfract_user/hyfract_webapp/simulation_inputs/prod_output.vtu",shell=True) 
        process = subprocess.run("rm /home/hyfract_user/hyfract_webapp/simulation_inputs/drawout.txt",shell=True) 
        # process = subprocess.run("rm /home/hyfract_user/hyfract_webapp/simulation_inputs/prod_output_2.vtu",shell=True)    

        inputdata_executable_full_path = os.path.join(INPUTDATA_GENERATOR_DIR, INPUTDATA_GENERATOR_EXECUTABLE_NAME)
        command_to_run_input_gen = [inputdata_executable_full_path]

        logger.info(f"Running input data generator: {' '.join(command_to_run_input_gen)}")
        process = subprocess.run(
            command_to_run_input_gen,
            capture_output=True,
            text=True,
            check=False, # We will check the return code manually
            cwd=INPUTDATA_GENERATOR_DIR
        )

        # --- 3. Check if the executable ran successfully ---
        if process.returncode != 0:
            error_message = f"Input data generator executable failed with return code {process.returncode}."
            logger.error(f"{error_message} Stderr: {process.stderr}")
            # Raise an HTTPException, which FastAPI will send to the frontend
            raise HTTPException(status_code=500, detail=f"{error_message} Details: {process.stderr}")

        # --- 4. Save the output from the successful executable run ---
        logger.info("Input data generator successful.")
        generated_dat_filename = "generated_output.dat"
        #
        # --- THIS IS THE CORRECTED LINE ---
        # Using the correct directory variable: SIMULATION_INPUT_FILES_DIR
        #
        generated_dat_filepath = os.path.join(SIMULATION_INPUT_FILES_DIR, generated_dat_filename)
        with open(generated_dat_filepath, "w") as f:
            f.write(process.stdout)
        
        # Run HF.
        working_dir = INPUTDATA_GENERATOR_DIR
        process = subprocess.Popen(["/home/hyfract_user/hyfract_webapp/simulation_inputs/FUN1"], cwd=working_dir)

        logger.info(f"Simulation running...")





        return {
            # "message": "Simulation running123...",
            "message": "",
            "output_filename": generated_dat_filename,
            "stdout": process.stdout,
            "return_code": process.returncode,
        }



    except FileNotFoundError as e:
        logger.error(f"A required file or executable was not found: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Server configuration error: A required file was not found: {e.name}")
    except Exception as e:
        logger.error(f"An unexpected error occurred in simulation endpoint: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"An unexpected server error occurred: {str(e)}")



# @app.post("/api/visualize-fracturing-results")
# async def handle_visualize_fracturing_results():
    # """
    # Signals the running Trame service to reload its data.
    # Assumes Trame is managed by systemd and is always running.
    # """
    # logger.info("Received POST to /api/visualize-fracturing-results. Signaling Trame to reload.")

    # try:
    #     # The Trame service is always running, just send it the reload command.
    #     async with httpx.AsyncClient(timeout=10.0) as client:
    #         # TRAME_RESULTS_URL is "http://127.0.0.1:8080"
    #         response = await client.get(f"{TRAME_RESULTS_URL}/api/reload-data")
            
    #         # This will raise an error if the Trame server returns a 4xx or 5xx status
    #         response.raise_for_status() 
            
    #     logger.info("Successfully signaled Trame to reload data.")
    #     return {"message": "Reload signal sent to Trame visualization server."}

    # except httpx.ConnectError as e:
    #     logger.error(f"Could not connect to Trame service at {TRAME_RESULTS_URL}. Is it running? Error: {e}")
    #     raise HTTPException(status_code=503, detail="Visualization service is currently unavailable. Please try again in a moment.")
        
    # except httpx.HTTPStatusError as e:
    #     logger.error(f"Trame service returned an error status {e.response.status_code}: {e.response.text}")
    #     raise HTTPException(status_code=500, detail=f"Visualization service reported an error: {e.response.text}")
        
    # except Exception as e:
    #     logger.error(f"An unexpected error occurred while communicating with Trame: {e}", exc_info=True)
    #     raise HTTPException(status_code=500, detail="An unexpected error occurred.")




@app.post("/api/get-wellbore-data", response_model=WellboreData)
async def get_wellbore_data():
    if not os.path.exists(SIMULATION_OUTPUT_FILE):
        raise HTTPException(status_code=404, detail=f"Data file not found: {SIMULATION_OUTPUT_FILE}")

    times, widths1, widths2 = [], [], []
    try:
        with open(SIMULATION_OUTPUT_FILE, 'r') as f:
            lines = f.readlines()[2:]
            for line in lines:
                parts = line.strip().split()
                if len(parts) >= 3:
                    times.append(float(parts[0]))
                    widths1.append(float(parts[1]))
                    widths2.append(float(parts[2]))
    except (IOError, ValueError) as e:
        raise HTTPException(status_code=500, detail=f"Error reading or parsing data file: {e}")

    return WellboreData(time=times, width1=widths1, width2=widths2)

@app.on_event("shutdown")
def shutdown_event():
    global trame_results_process_handler
    logger.info("FastAPI application is shutting down.")
    if trame_results_process_handler and trame_results_process_handler.poll() is None:
        logger.warning(f"Terminating active Trame process group (PID: {trame_results_process_handler.pid})")
        try:
            os.killpg(os.getpgid(trame_results_process_handler.pid), signal.SIGTERM)
            trame_results_process_handler.wait(timeout=5)
            logger.info("Trame process terminated gracefully.")
        except Exception as e:
             logger.error(f"Error during Trame shutdown: {e}")





@app.get("/api/simulation-status")
async def get_simulation_status():
    """
    Provides a complete status update on the simulation.
    - Checks if the FUN1 process is running.
    - If running, reports progress.
    - If not running, determines if the last run was completed or if it's idle.
    """
    status1, pids1 = get_simulation_state("FUN1")
    status2, pids2 = get_simulation_state("FUN2")


    if status1 == "running":
        # SIMULATION IS CURRENTLY RUNNING
        # We can safely assume the first PID in the list is the main one.
        pid1 = pids1[0] if pids1 else None

        # Reuse the progress checking logic
        files = glob.glob(os.path.join(INPUTDATA_GENERATOR_DIR, "simulation_output_t*.vtu"))
        max_step = 0
        pattern = re.compile(r"simulation_output_t(\d+)\.vtu")
        for f in files:
            match = pattern.search(os.path.basename(f))
            if match:
                step = int(match.group(1))
                if step > max_step:
                    max_step = step
        
        return {
            "status": "Running1",
            "job_id": pid1,
            "current_step": max_step,
            "total_steps": read_total_steps_from_config(),
        }
    elif status2 == "running":
        pid2 = pids2[0] if pids2 else None
        return {
            "status": "Running2",
            "job_id": pid2,
                }
    else:
        if status1 == "zombie":
            # SIMULATION IS NOT ACTIVELY RUNNING (could be finished, idle, or zombie)
            # Zombies mean the last run finished but wasn't cleaned up.
            # We can treat this as "Finished". The next run will clean them up.
            logger.warning(f"Found lingering zombie processes for FUN1 {pids1}")
            
            total_steps = read_total_steps_from_config()
            # Pad the step number with leading zeros to match the filename format (e.g., t00100)
            final_file_path = os.path.join(INPUTDATA_GENERATOR_DIR, f"simulation_output_t{total_steps:05d}.vtu")
            
            # A simple check: if the last expected file exists, we assume it finished.
            if os.path.exists(final_file_path):
                return {
                    "status": "Finished1",
                    "job_id": None,
                    "current_step": total_steps,
                    "total_steps": total_steps,
                }
            # # Otherwise, we assume it's idle
            # return {"status": "Idle", "job_id": None}

        elif status2 == "zombie":
            # SIMULATION IS NOT ACTIVELY RUNNING (could be finished, idle, or zombie)
            # Zombies mean the last run finished but wasn't cleaned up.
            # We can treat this as "Finished". The next run will clean them up.
            logger.warning(f"Found lingering zombie processes for FUN2 {pids2}")
            
            # Pad the step number with leading zeros to match the filename format (e.g., t00100)
            final_file_path2 = os.path.join(INPUTDATA_GENERATOR_DIR, f"prod_output.vtu")
            
            # A simple check: if the last expected file exists, we assume it finished.
            if os.path.exists(final_file_path2):
                return {
                    "status": "Finished2",
                    "job_id": None,
                }
        else:
            # # Otherwise, we assume it's idle
            # return {"status": "Idle", "job_id": None}


            # Create a Path object for the file
            file_path = Path("/home/hyfract_user/hyfract_webapp/simulation_inputs/drawout.txt")
            if file_path.is_file():
                
                file_content = ""
                file_content = file_path.read_text()
                return {"status": "ProdDone", "job_id": None}
            else:
                return {"status": "Idle", "job_id": None}

            # # Initialize a variable to hold the content
            # file_content = ""











@app.post("/api/run-production-simulation")
async def handle_run_production_simulation(payload: ProductionRequestPayload):
    logger.info(f"Received POST to /api/run-production-simulation with payload: {payload.dict()}")
    
    prodinput_filename = "/home/hyfract_user/hyfract_webapp/simulation_inputs/prod_input.in"
    
    # List of simulation processes to check
    sim_processes_to_check = ["FUN1", "FUN2"]
    all_zombie_pids = []

    # 1. Loop through each process name to check its state
    for process_name in sim_processes_to_check:
        status, pids = get_simulation_state(process_name)

        if status == "running":
            logger.warning(f"Request rejected: An active simulation is already running with PID(s): {pids}.")
            # Use HTTPException with 409 Conflict to send a specific error to the frontend
            raise HTTPException(
                status_code=409,  # 409 Conflict
                detail=f"A simulation is already running. Please wait for it to complete."
            )
        
        elif status == "zombie":    
            logger.info(f"Found zombie processes with PIDs: {pids}.")
            all_zombie_pids.extend(pids)

    # 2. After checking all processes, clean up any zombies that were found
    if all_zombie_pids:
        # Use set to ensure we don't try to kill the same PID twice if it's somehow duplicated
        unique_zombie_pids = list(set(all_zombie_pids))
        logger.warning(f"Cleaning up zombie simulation processes with PIDs: {unique_zombie_pids}.")
        kill_processes(unique_zombie_pids)
        # Allow execution to continue after cleanup

    # --- End of Modified Section ---

    # If the code reaches this point, it means no simulations were actively running,
    # and any zombie processes have been cleaned up.
    logger.info("No active simulations found. Proceeding with the request.")


    try:
        process = subprocess.run("rm /home/hyfract_user/hyfract_webapp/simulation_inputs/prod_input_2.in",shell=True)  
        process = subprocess.run("rm /home/hyfract_user/hyfract_webapp/simulation_inputs/prod_output.vtu",shell=True)        
        process = subprocess.run("cp /home/hyfract_user/hyfract_webapp/simulation_inputs/prod_input.in  /home/hyfract_user/hyfract_webapp/simulation_inputs/prod_input_2.in",shell=True)
        process = subprocess.run("rm /home/hyfract_user/hyfract_webapp/simulation_inputs/drawout.txt",shell=True) 
        prodinput_filename = "/home/hyfract_user/hyfract_webapp/simulation_inputs/prod_input_2.in"



        # --- Step 1: Read the existing file content ---
        with open(prodinput_filename, 'r') as f:
            lines = f.readlines()

        # if not lines:
        #     raise HTTPException(status_code=400, detail=f"Input file '{prodinput_filename}' is empty.")

        # # --- Step 2: Get the number from the last line and validate it ---
        # last_line = lines[-1].strip()

        # # print(last_line)


        # try:
        #     repeat_count = payload.num_cracks
        # except ValueError:
        #     raise HTTPException(
        #         status_code=400,
        #         detail=f"Error in production input file"
        #     )
        
        repeat_count = payload.num_cracks
        # --- Step 3: Prepare the new content for the file ---
        # Start with all lines except the last one
        # new_content_lines = "   \n"
        new_content_lines = ["   \n"]


        # 2. Define the pressure value and create the formatted line to be repeated.
        #    The multiplication by 1,000,000 (from your commented code) is now
        #    correctly applied to the number, not the string.
        drawout_pressure_value = payload.drawout_pressure * (-1000000.0)
        drawout_pressure_line = f"{drawout_pressure_value}\n"

        # 3. Extend the list with the repeated pressure line. This part of your logic was correct.
        new_lines_to_add = [drawout_pressure_line] * repeat_count
        new_content_lines.extend(new_lines_to_add)

        # 4. Append the converted oil viscosity line.
        oil_viscosity_in_pas = payload.oil_viscosity / 1000.0
        new_content_lines.append(f"{oil_viscosity_in_pas}\n")

        # 5. Append the converted permeability, FORMATTING it to avoid scientific notation.
        #    The ":.18f" specifier forces the number to be written as a full decimal.
        permeability_in_m2 = payload.medium_permeability * 9.869233e-16
        new_content_lines.append(f"{permeability_in_m2:.18f}\n")

        # --- Step 4: Write the new content back to the file ---
        with open(prodinput_filename, 'a') as f:  # <--- The only change is here
            f.writelines(new_content_lines)

        # Here, you would write the production parameters to a specific input file
        # For example:
        logger.info(f"Writing production parameters into input file.")

        # process = subprocess.run("/home/hyfract_user/hyfract_webapp/simulation_inputs/FUN2",shell=True)
        # The command to execute
        command = ["/home/hyfract_user/hyfract_webapp/simulation_inputs/FUN2"]
        
        # The working directory for the command
        working_dir = "/home/hyfract_user/hyfract_webapp/simulation_inputs"

        process = subprocess.Popen(command, cwd=working_dir)
        logger.info(f"Production simulation running.")
        
        
        # process = subprocess.run("mv /home/hyfract_user/hyfract_webapp/simulation_inputs/drawout.txt  /home/hyfract_user/hyfract_webapp/static",shell=True)
        


        # --- THIS IS THE CRITICAL FIX ---
        # Always return a valid JSON object upon successful launch.
        pid = pids[0] if pids else None
        return {
            # "message": "Production simulation done.",
            "message": " ",
            "job_id": pid
        }

    except FileNotFoundError as e:
        logger.error(f"Production simulation executable not found: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Server configuration error: A required file was not found: {e.filename}")
    except Exception as e:
        logger.error(f"An unexpected error occurred during production simulation startup: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"An unexpected server error occurred: {str(e)}")    


    # try:

    #     inputdata_executable_full_path = os.path.join(INPUTDATA_GENERATOR_DIR, INPUTDATA_GENERATOR_EXECUTABLE_NAME)
    #     command_to_run_input_gen = [inputdata_executable_full_path]

    #     logger.info(f"Running input data generator: {' '.join(command_to_run_input_gen)}")
    #     process = subprocess.run(
    #         command_to_run_input_gen,
    #         capture_output=True,
    #         text=True,
    #         check=False, # We will check the return code manually
    #         cwd=INPUTDATA_GENERATOR_DIR
    #     )

    #     # --- 3. Check if the executable ran successfully ---
    #     if process.returncode != 0:
    #         error_message = f"Input data generator executable failed with return code {process.returncode}."
    #         logger.error(f"{error_message} Stderr: {process.stderr}")
    #         # Raise an HTTPException, which FastAPI will send to the frontend
    #         raise HTTPException(status_code=500, detail=f"{error_message} Details: {process.stderr}")

    #     # --- 4. Save the output from the successful executable run ---
    #     logger.info("Input data generator successful.")
    #     generated_dat_filename = "generated_output.dat"
    #     #
    #     # # --- THIS IS THE CORRECTED LINE ---
    #     # # Using the correct directory variable: SIMULATION_INPUT_FILES_DIR
    #     # #
    #     # generated_dat_filepath = os.path.join(SIMULATION_INPUT_FILES_DIR, generated_dat_filename)
    #     # with open(generated_dat_filepath, "w") as f:
    #     #     f.write(process.stdout)
        
    #     # # Run HF.
    #     # working_dir = INPUTDATA_GENERATOR_DIR
    #     # process = subprocess.Popen(["/home/hyfract_user/hyfract_webapp/simulation_inputs/FUN1"], cwd=working_dir)

    #     # logger.info(f"Simulation running...")



    #     # Here you would typically run your main simulation executable.
    #     # For now, we assume success after the input generation.

    #     return {
    #         "message": "Simulation running...",
    #         "output_filename": generated_dat_filename,
    #         "stdout": process.stdout,
    #         "return_code": process.returncode,
    #     }



    # except FileNotFoundError as e:
    #     logger.error(f"A required file or executable was not found: {e}", exc_info=True)
    #     raise HTTPException(status_code=500, detail=f"Server configuration error: A required file was not found: {e.name}")
    # except Exception as e:
    #     logger.error(f"An unexpected error occurred in simulation endpoint: {e}", exc_info=True)
    #     raise HTTPException(status_code=500, detail=f"An unexpected server error occurred: {str(e)}")
