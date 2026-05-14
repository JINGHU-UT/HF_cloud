// Wait for the entire HTML document to be fully loaded and parsed
document.addEventListener('DOMContentLoaded', () => {
    console.log("Script loaded and DOM fully parsed.");

    // Get references to various HTML elements by their IDs
    const form = document.getElementById('simulationForm');
    const fluidTypeSelect = document.getElementById('fluidType');
    const newtonianParamsDiv = document.getElementById('newtonianParams');
    const powerLawParamsDiv = document.getElementById('powerLawParams');

    const jobIdSpan = document.getElementById('jobId');
    const jobStatusSpan = document.getElementById('jobStatus');
    const jobErrorDiv = document.getElementById('jobError');
    const jobResultsDiv = document.getElementById('jobResults');
    // const trameFrame = document.getElementById('trameFrame'); // Not directly manipulated for src now

    // The "TEMPORARY TEST CODE" that forced iframe src is removed.
    // The iframe src is now set directly in index.html to point to the
    // self-contained Trame time series viewer application.

    // Function to toggle visibility of fluid parameter input sections
    function toggleFluidParams() {
        if (!fluidTypeSelect || !newtonianParamsDiv || !powerLawParamsDiv) {
            return;
        }
        if (fluidTypeSelect.value === '1') { // Newtonian
            newtonianParamsDiv.style.display = 'block';
            powerLawParamsDiv.style.display = 'none';
        } else { // Power Law
            newtonianParamsDiv.style.display = 'none';
            powerLawParamsDiv.style.display = 'block';
        }
    }

    // Initial call and event listener for fluid params visibility
    if (fluidTypeSelect) {
        toggleFluidParams();
        fluidTypeSelect.addEventListener('change', toggleFluidParams);
    }

    // Update current year in footer
    const currentYearSpan = document.getElementById('currentYear');
    if (currentYearSpan) {
        currentYearSpan.textContent = new Date().getFullYear();
    }

    // Event listener for the simulation form submission (for other simulations)
    if (form) {
        form.addEventListener('submit', async (event) => {
            event.preventDefault(); // Prevent default HTML form submission

            if (jobStatusSpan) jobStatusSpan.textContent = 'Submitting...';
            if (jobIdSpan) jobIdSpan.textContent = '-';
            if (jobErrorDiv) jobErrorDiv.innerHTML = '';
            if (jobResultsDiv) jobResultsDiv.innerHTML = '';
            // We are not changing the trameFrame.src here anymore for this form,
            // as it's dedicated to the time series viewer.
            // If this form is for a *different* visualization, you'd need another iframe or logic.

            const formData = {
                material_id: "ISOUN",
                youngs_modulus: parseFloat(document.getElementById('youngsModulus').value),
                poissons_ratio: parseFloat(document.getElementById('poissonsRatio').value),
                fluid_type_id: document.getElementById('fluidType') ? parseInt(document.getElementById('fluidType').value) : 2,
                initial_pressure: parseFloat(document.getElementById('initialPressure').value)
            };

            const fluidTypeElement = document.getElementById('fluidType');
            if (fluidTypeElement && fluidTypeElement.value === '1') {
                formData.viscosity = parseFloat(document.getElementById('viscosity').value);
            } else {
                formData.consistency_k = parseFloat(document.getElementById('consistencyK').value);
                formData.power_law_n = parseFloat(document.getElementById('powerLawN').value);
            }
            
            console.log("Submitting simulation parameters (separate from time series viewer):", formData);

            try {
                const response = await fetch('/api/start-simulation', { // This API is for your other simulation
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(formData)
                });
                const result = await response.json();

                if (response.ok) {
                    if (jobIdSpan) jobIdSpan.textContent = result.job_id || '-';
                    if (jobStatusSpan) jobStatusSpan.textContent = result.status || 'Submitted';
                    if (result.job_id) {
                        // If this simulation also produces a VTK file for a *different* Trame instance,
                        // you would need logic here to handle that.
                        // For now, this form is independent of the time series viewer.
                        console.log("Simulation submitted, Job ID:", result.job_id);
                        // pollStatus(result.job_id); // You might have a similar polling for this job
                    }
                } else {
                    if (jobStatusSpan) jobStatusSpan.textContent = 'Submission Failed';
                    if (jobErrorDiv) jobErrorDiv.textContent = result.error || `Server error: ${response.status}`;
                }
            } catch (error) {
                console.error('Error submitting simulation:', error);
                if (jobStatusSpan) jobStatusSpan.textContent = 'Submission Error';
                if (jobErrorDiv) jobErrorDiv.textContent = 'Failed to connect to the server. ' + error.message;
            }
        });
    }
    // The pollStatus function might be needed if the left-panel form
    // triggers simulations that you want to track and potentially visualize separately.
    // For the dedicated time-series viewer, polling is not initiated from this script.
});
